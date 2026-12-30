"""ADR drafts for the panel (decision #47): request a generation, edit the
draft, publish it (or publish from the template); and the state changes the
worker's ``kb.adr_draft`` job makes (``kb.jobs``).

With AI on, an accepted decision's ``kb_adr_requests`` row waits as
``awaiting_draft`` (``adr.request_adr``). From there:

* **Generate** (the operator only): a ``kb_adr_drafts`` row ``generating``,
  the request ``generating``, job ``kb.adr_draft`` queued. The job writes
  the draft (``adr_generate``) and the request becomes ``drafted``; a
  failure puts it back where it was (``drafted`` when an earlier draft is
  still current, else ``awaiting_draft``) with the draft's error. A
  generation never replaces drafts the operator edited without
  ``replace_edits``.
* **Edit**: the operator rewrites the current draft (``drafted`` only).
* **Publish**: ``drafted`` -> ``pending`` with ``generator='model'`` and the
  draft's id; ``from_template`` from ``awaiting_draft`` or ``drafted`` ->
  ``pending`` with ``generator='template'``. Either way ``kb.create_adr`` then
  creates the page as before, rendering from the stored draft for ``model``
  (a retry never asks the model again). Both work whatever the AI setting.

Like ``specs.service``: every function refuses actors that may not act,
raises a ``DomainError``, writes one audit row for a human's write (sizes
and ids, never the draft's text), announces the change (an ``adr_draft``
frame on the ``kb`` channel) and never commits; ``kb.jobs`` says where the
job commits mid-way. Generations are limited per hour
(``BEACON_ADR_GENERATE_PER_HOUR``), counted from the audit log.
"""

from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, projects
from beacon.ai.endpoints import CALLER_ADR
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden, NotFound, TooManyRequests, Unprocessable
from beacon.ingest.redaction import cut
from beacon.kb import adr, events
from beacon.kb.adr_content import MAX_ERROR_CHARS, AdrDraftContent
from beacon.kb.adr_generate import GENERATE_TIMEOUT_SECONDS, DraftInputs, Generated
from beacon.models import AuditEntry, Job, KbAdrDraft, KbAdrRequest, Project, Pull, Task
from beacon.worker.jobs import enqueue, is_open

JOB: Final = "kb.adr_draft"
# Reading the change trail and one model call; the worker stops an attempt
# after this long.
TIMEOUT_SECONDS: Final = GENERATE_TIMEOUT_SECONDS
# The audit action of a requested generation; the hourly limit counts them.
GENERATE_ACTION: Final = "kb.adr_draft_generate"
EDIT_ACTION: Final = "kb.adr_draft_edit"
PUBLISH_ACTION: Final = "kb.adr_publish"
# A generation without progress for this long, and without an open job, was
# lost by the worker.
STALE_AFTER: Final = timedelta(minutes=15)

AI_OFF: Final = "AI is off (BEACON_AI_BASE_URL is not set)"
GENERATING: Final = "a draft of this ADR is already being generated"
EDITED: Final = "you edited the current draft; confirm that the new one replaces your edits"
STALE_ERROR: Final = "the generation did not finish; generate the draft again"
RATE_LIMITED: Final = (
    "over {} ADR draft generations an hour (BEACON_ADR_GENERATE_PER_HOUR); wait a while"
)
# The request states a generation may start from, and Publish from template.
DRAFTABLE: Final = ("awaiting_draft", "drafted")


def _check_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the operator drafts and publishes ADRs")


def _check_model(settings: Settings, model: str) -> None:
    if not settings.ai_enabled:
        raise Conflict(AI_OFF, code="ai_off")
    # Refused here, not by the worker: an OpenRouter model that may not see
    # ADR material (BEACON_OPENROUTER_PURPOSES) would only fail later.
    offered = settings.models_for(CALLER_ADR)
    if model not in offered:
        raise Unprocessable(
            f"{model!r} is not one of the models offered for ADRs ({', '.join(offered)})",
            code="unknown_model",
        )


async def _check_rate(db: AsyncSession, actor: Principal, settings: Settings) -> None:
    """Refuse a generation over ``adr_generate_per_hour`` in the last hour,
    counted from the append-only audit log (as ``specs.service``)."""
    # One request of this principal at a time until its commit, so concurrent
    # requests cannot all pass the count. Taken after the request's lock.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.adr_rate'), hashtext(:who))"),
        {"who": f"{actor.kind}:{actor.id}"},
    )
    requested = await db.scalar(
        select(func.count())
        .select_from(AuditEntry)
        .where(
            AuditEntry.action == GENERATE_ACTION,
            AuditEntry.actor_kind == actor.kind,
            AuditEntry.actor_id == actor.id,
            AuditEntry.at > utcnow() - timedelta(hours=1),
        )
    )
    limit = settings.adr_generate_per_hour
    if requested is not None and requested >= limit:
        raise TooManyRequests(RATE_LIMITED.format(limit), code="adr_rate_limited")


async def lock_request(db: AsyncSession, request_id: int) -> KbAdrRequest:
    request = await db.get(KbAdrRequest, request_id, with_for_update=True, populate_existing=True)
    if request is None:
        raise NotFound(f"no ADR request {request_id}")
    return request


async def current(db: AsyncSession, request_id: int) -> KbAdrDraft | None:
    """The request's current draft (done, the one Publish uses)."""
    found: KbAdrDraft | None = await db.scalar(
        select(KbAdrDraft).where(KbAdrDraft.request_id == request_id, KbAdrDraft.is_current)
    )
    return found


async def latest(db: AsyncSession, request_id: int) -> KbAdrDraft | None:
    """The request's newest generation, whatever its status."""
    found: KbAdrDraft | None = await db.scalar(
        select(KbAdrDraft)
        .where(KbAdrDraft.request_id == request_id)
        .order_by(KbAdrDraft.id.desc())
        .limit(1)
    )
    return found


async def announce(db: AsyncSession, request: KbAdrRequest) -> None:
    await events.announce_adr_draft(
        db, project_id=request.project_id, request_id=request.id, state=request.state
    )


# --- requesting a generation --------------------------------------------------------------


async def request_generation(
    db: AsyncSession,
    actor: Principal,
    request_id: int,
    *,
    model: str,
    pull: int | None,
    compare: str | None,
    replace_edits: bool,
    settings: Settings,
) -> KbAdrDraft:
    """Queue a generation of the request's draft (the caller commits). The
    current draft stays until the new one is done; a failed one leaves it.

    Raises:
        Forbidden: not the operator.
        Conflict: AI is off (``ai_off``), the project is archived, a
            generation is open (``adr_generating``), the request is past
            drafting (``adr_not_draftable``), or the current draft holds the
            operator's edits and ``replace_edits`` is false (``adr_edited``).
        Unprocessable: the model is not offered (``unknown_model``).
        NotFound: no such request.
        TooManyRequests: over the hourly limit (``adr_rate_limited``).
    """
    _check_human(actor)
    _check_model(settings, model)
    request = await lock_request(db, request_id)
    project = await db.get_one(Project, request.project_id)
    projects.require_active(project)
    await _check_rate(db, actor, settings)
    await fail_stale(db, request_id=request.id)
    if request.state == "generating":
        raise Conflict(GENERATING, code="adr_generating")
    if request.state not in DRAFTABLE:
        raise Conflict(f"the ADR request is {request.state}", code="adr_not_draftable")
    now_current = await current(db, request.id)
    if now_current is not None and now_current.edited and not replace_edits:
        raise Conflict(EDITED, code="adr_edited")
    draft = KbAdrDraft(
        request_id=request.id,
        status="generating",
        model=model,
        edited=False,
        sources=[],
        pull_hint=pull,
        compare_hint=compare,
        created_by=actor.id,
        created_at=utcnow(),
        is_current=False,
    )
    db.add(draft)
    request.state = "generating"
    await db.flush()
    await enqueue(
        db,
        JOB,
        {"draft_id": draft.id},
        dedupe_key=f"{JOB}:{draft.id}",
        # No retry: a failed generation says so, and the operator asks again.
        max_attempts=1,
    )
    audit.record(
        db,
        actor,
        GENERATE_ACTION,
        target=f"adr-request:{request.id}",
        payload={
            "draft_id": draft.id,
            "model": model,
            "pull": pull,
            "compare": compare,
            "replace_edits": replace_edits,
        },
        detail=audit.detail(model=model, pull=pull, replace_edits=replace_edits),
    )
    await announce(db, request)
    return draft


# --- the job's state changes ---------------------------------------------------------------


async def _lock_draft(
    db: AsyncSession, draft_id: int
) -> tuple[KbAdrRequest | None, KbAdrDraft | None]:
    """The draft and its request, both locked: the request first, as every
    writer here does."""
    request_id = await db.scalar(select(KbAdrDraft.request_id).where(KbAdrDraft.id == draft_id))
    if request_id is None:
        return None, None
    request = await db.get(KbAdrRequest, request_id, with_for_update=True, populate_existing=True)
    draft = await db.get(KbAdrDraft, draft_id, with_for_update=True, populate_existing=True)
    return request, draft


async def begin(db: AsyncSession, draft_id: int) -> DraftInputs | None:
    """Mark the generation started; None when it is not open any more (failed
    as stale, or its request gone). The job commits right after."""
    request, draft = await _lock_draft(db, draft_id)
    if request is None or draft is None or draft.status != "generating":
        return None
    # The stale sweep measures from here.
    draft.started_at = utcnow()
    return DraftInputs(
        draft_id=draft.id,
        request_id=request.id,
        project_id=request.project_id,
        ledger_seq=request.ledger_seq,
        supersedes_entry_id=request.supersedes_entry_id,
        model=draft.model,
        pull=draft.pull_hint,
        compare=draft.compare_hint,
    )


async def complete(db: AsyncSession, draft_id: int, generated: Generated) -> None:
    """Store the draft as the request's current one; the request is ``drafted``.
    Only a generation still open is written."""
    request, draft = await _lock_draft(db, draft_id)
    if request is None or draft is None or draft.status != "generating":
        return
    await db.execute(
        update(KbAdrDraft)
        .where(KbAdrDraft.request_id == request.id, KbAdrDraft.is_current)
        .values(is_current=False)
    )
    draft.status = "done"
    draft.content = generated.content.model_dump(mode="json")
    draft.sources = [source.model_dump(mode="json") for source in generated.sources]
    draft.head_sha = generated.head_sha
    draft.task_id = generated.task_id
    draft.repo = generated.repo
    draft.pull_number = generated.pull_number
    draft.finished_at = utcnow()
    draft.is_current = True
    if request.state == "generating":
        request.state = "drafted"
    await announce(db, request)


async def fail(db: AsyncSession, draft_id: int, error: str) -> None:
    request, draft = await _lock_draft(db, draft_id)
    if request is None or draft is None or draft.status != "generating":
        return
    await _fail_draft(db, request, draft, error, utcnow())


async def _fail_draft(
    db: AsyncSession, request: KbAdrRequest, draft: KbAdrDraft, error: str, now: datetime
) -> None:
    draft.status = "failed"
    draft.error = cut(error, MAX_ERROR_CHARS)
    draft.finished_at = now
    if request.state == "generating":
        has_current = await current(db, request.id) is not None
        request.state = "drafted" if has_current else "awaiting_draft"
    await announce(db, request)


async def fail_stale(db: AsyncSession, *, request_id: int | None = None) -> int:
    """Fail the lost generations (of one request, or all); returns how many.

    Lost: the worker gave up on its job, or no progress for ``STALE_AFTER``
    (since ``started_at``, else ``created_at``) and no open job, which covers
    a job row that is gone. While its job waits or runs, a generation is only
    slow. The caller holds the request's lock when ``request_id`` is given;
    the sweep locks each request itself."""
    now = utcnow()
    last_progress = func.coalesce(KbAdrDraft.started_at, KbAdrDraft.created_at)
    own_job = Job.payload["draft_id"].as_integer() == KbAdrDraft.id
    given_up = exists().where(Job.kind == JOB, own_job, Job.failed_at.is_not(None))
    abandoned = and_(last_progress < now - STALE_AFTER, ~is_open(JOB, own_job))
    statement = select(KbAdrDraft.id).where(
        KbAdrDraft.status == "generating", or_(abandoned, given_up)
    )
    if request_id is not None:
        statement = statement.where(KbAdrDraft.request_id == request_id)
    failed = 0
    for draft_id in (await db.scalars(statement)).all():
        request, draft = await _lock_draft(db, draft_id)
        if request is None or draft is None or draft.status != "generating":
            continue
        await _fail_draft(db, request, draft, STALE_ERROR, now)
        failed += 1
    return failed


# --- reading, editing, publishing ---------------------------------------------------------


async def is_stale(db: AsyncSession, draft: KbAdrDraft) -> bool:
    """The draft's pull request moved on since it was written: the task's
    pull request has another head commit (as Beacon last saw it; no network call)."""
    if draft.task_id is None or draft.head_sha is None:
        return False
    head = await db.scalar(
        select(Pull.head_sha)
        .join(Task, Task.pull_id == Pull.pull_id)
        .where(Task.task_id == draft.task_id)
    )
    return head is not None and head != draft.head_sha


async def edit(
    db: AsyncSession, actor: Principal, request_id: int, content: AdrDraftContent
) -> KbAdrDraft:
    """The operator rewrites the current draft (the caller commits).

    Raises:
        Forbidden: not the operator.
        NotFound: no such request.
        Conflict: a generation is open (``adr_generating``), or there is no
            draft to edit (``adr_not_editable``).
    """
    _check_human(actor)
    request = await lock_request(db, request_id)
    if request.state == "generating":
        raise Conflict(GENERATING, code="adr_generating")
    draft = await current(db, request.id)
    if request.state != "drafted" or draft is None:
        raise Conflict(
            f"the ADR request is {request.state}; only a draft is edited",
            code="adr_not_editable",
        )
    draft.content = content.model_dump(mode="json")
    draft.edited = True
    audit.record(
        db,
        actor,
        EDIT_ACTION,
        target=f"adr-request:{request.id}",
        payload={"draft_id": draft.id, **_counts(content)},
        # Sizes, never the draft's text.
        detail=audit.detail(draft=draft.id, **_counts(content)),
    )
    await announce(db, request)
    return draft


def _counts(content: AdrDraftContent) -> dict[str, int]:
    return {
        "options": len(content.options),
        "open_questions": len(content.open_questions),
        "cited": len(content.cited_seqs),
        "chars": len(content.context) + len(content.decision),
    }


async def publish(
    db: AsyncSession, actor: Principal, request_id: int, *, from_template: bool, now: datetime
) -> KbAdrRequest:
    """Queue the page: from the current draft, or from the template alone
    (the caller commits). Works whatever the AI setting.

    Raises:
        Forbidden: not the operator.
        NotFound: no such request.
        Conflict: a generation is open (``adr_generating``), or the request
            is not waiting for a draft or holding one (``adr_not_publishable``).
    """
    _check_human(actor)
    request = await lock_request(db, request_id)
    if request.state == "generating":
        raise Conflict(GENERATING, code="adr_generating")
    draft = None if from_template else await current(db, request.id)
    allowed = DRAFTABLE if from_template else ("drafted",)
    if request.state not in allowed or (not from_template and draft is None):
        raise Conflict(
            f"the ADR request is {request.state}; nothing to publish",
            code="adr_not_publishable",
        )
    request.state = "pending"
    request.generator = "template" if draft is None else "model"
    request.draft_id = None if draft is None else draft.id
    request.attempts = 0
    request.error = None
    await adr.enqueue(db, request.id, f"publish-{int(now.timestamp() * 1000)}")
    audit.record(
        db,
        actor,
        PUBLISH_ACTION,
        target=f"adr-request:{request.id}",
        payload={"generator": request.generator, "draft_id": request.draft_id},
        detail=audit.detail(generator=request.generator, draft=request.draft_id),
    )
    await announce(db, request)
    return request


async def awaiting_count(db: AsyncSession) -> int:
    """ADR requests waiting for the operator (no draft yet, or a draft to
    review), in active projects only."""
    count = await db.scalar(
        select(func.count())
        .select_from(KbAdrRequest)
        .join(Project, Project.project_id == KbAdrRequest.project_id)
        .where(KbAdrRequest.state.in_(DRAFTABLE), Project.archived_at.is_(None))
    )
    return int(count or 0)
