"""Spec writes for the panel: request a generation, edit, delete; and the
state changes the worker's job makes (``specs.jobs``).

Like the Board's services (``board/tasks.py``), every function refuses actors that may not act,
raises a ``DomainError`` rather than an HTTP error, writes one audit row
for a human's write, announces the change, and never commits (the caller
owns the transaction; ``specs.jobs`` says where it commits mid-job).

Only the operator (the human principal) edits or deletes a spec: a spec
steers the session that takes the task, so neither a session nor the
orchestrator may rewrite one. A session may only *request* a generation
(MCP ``task_spec_generate``), for a task of its own project that is queued
or the one it holds, never over the owner's edits.

**Frames.** A change to a task's spec sends the task's ``task`` frame (the
panel re-reads the task); a draft, which has no task yet, sends a
``task_spec`` frame ``{spec_id, status}``.
"""

from datetime import timedelta
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.ai.endpoints import CALLER_SPEC
from beacon.auth.principals import Principal
from beacon.board import tasks as board_tasks
from beacon.board.tasks import Acceptance, Brief, Ident, Title
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.tasks import TaskStatus
from beacon.errors import Conflict, Forbidden, NotFound, TooManyRequests, Unprocessable
from beacon.ids import new_id
from beacon.models import Assignment, AuditEntry, ExecutionSpec, Job, Task
from beacon.realtime.bus import notify
from beacon.specs import store
from beacon.specs.content import OPEN_STATUSES, SpecEdit, SpecStatus, inputs_sha
from beacon.specs.tiers import tier_for
from beacon.worker.jobs import enqueue, is_open

GENERATE_JOB: Final = "task_spec_generate"
# Gathering the context and one model call; the worker stops an attempt
# after this long.
GENERATE_TIMEOUT_SECONDS: Final = 300
# The audit action of a requested generation; the hourly limit counts them.
GENERATE_ACTION: Final = "task.spec_generate"
# A generation without progress for this long, and without an open job, was
# lost by the worker: the next request or the sweep fails it.
STALE_AFTER: Final = timedelta(minutes=15)

AI_OFF: Final = "AI is off (BEACON_AI_BASE_URL is not set)"
GENERATING: Final = "a spec of this task is already being generated"
EDITED: Final = "you edited the current spec; confirm that the new one replaces your edits"
NOT_EDITABLE: Final = "only a generated spec that is current (or a draft) can be edited"
STALE_ERROR: Final = "the generation did not finish; generate the spec again"
RATE_LIMITED: Final = (
    "over {} spec generations an hour (BEACON_SPEC_GENERATE_PER_HOUR); wait a while"
)


class DraftRequest(BaseModel):
    """``POST /api/task-specs``: generate a spec for a task not created yet
    (the New task dialog), from what the dialog holds so far."""

    model_config = ConfigDict(extra="forbid")

    project_id: Ident
    title: Title
    brief: Brief
    acceptance: Acceptance | None = None
    model: Ident


def _check_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the operator writes execution specs")


async def _check_may_generate(db: AsyncSession, actor: Principal, task: Task) -> None:
    """The operator may generate for any task; a session only for a task of
    its own project that is queued or the one it holds. The task is locked."""
    if actor.kind == "human":
        return
    if actor.kind != "session" or actor.session_id is None:
        raise Forbidden("only the operator or a session generates execution specs")
    if actor.project_id is None:
        raise Forbidden("this session belongs to no Beacon project (map its repository first)")
    if task.project_id != actor.project_id:
        # The same answer as for an unknown id: a session learns nothing
        # about other projects' tasks.
        raise NotFound(f"no task {task.task_id!r} in this session's project")
    held = await db.scalar(
        select(Assignment.task_id).where(
            Assignment.session_id == actor.session_id,
            Assignment.task_id == task.task_id,
            Assignment.released_at.is_(None),
        )
    )
    if held is None and task.status != TaskStatus.QUEUED:
        raise Forbidden("a session generates a spec only for a queued task or the one it holds")


def _check_model(settings: Settings, model: str) -> None:
    if not settings.ai_enabled:
        raise Conflict(AI_OFF, code="ai_off")
    # Refused here, not by the worker: an OpenRouter model that may not see
    # specs (BEACON_OPENROUTER_PURPOSES) would only fail the generation later.
    offered = settings.models_for(CALLER_SPEC)
    if model not in offered:
        raise Unprocessable(
            f"{model!r} is not one of the models offered for specs ({', '.join(offered)})",
            code="unknown_model",
        )


async def _check_rate(db: AsyncSession, actor: Principal, settings: Settings) -> None:
    """Refuse a generation over ``spec_generate_per_hour`` in the last hour.

    Counted from the audit log, which is append-only: deleting a spec does
    not give a generation back, and a refused request wrote no row.
    """
    # One request of this principal at a time from here until its commit
    # (a transaction-level advisory lock), so concurrent requests cannot all
    # pass the count below. Taken after any task lock, never before one.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.spec_rate'), hashtext(:who))"),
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
    limit = settings.spec_generate_per_hour
    if requested is not None and requested >= limit:
        raise TooManyRequests(RATE_LIMITED.format(limit), code="spec_rate_limited")


# --- requesting a generation --------------------------------------------------------------


async def request_draft(
    db: AsyncSession, actor: Principal, request: DraftRequest, *, settings: Settings
) -> ExecutionSpec:
    """Queue the generation of a draft spec (the caller commits).

    Raises:
        Forbidden: not the operator.
        Conflict: AI is off (``ai_off``), the project is archived.
        Unprocessable: the model is not offered (``unknown_model``).
        NotFound: no such project.
        TooManyRequests: over the hourly limit (``spec_rate_limited``).
    """
    _check_human(actor)
    _check_model(settings, request.model)
    await board_tasks.check_project(db, request.project_id)
    await _check_rate(db, actor, settings)
    spec = _new_row(
        actor,
        task_id=None,
        project_id=request.project_id,
        model=request.model,
        sha=inputs_sha(request.title, request.brief, request.acceptance),
    )
    db.add(spec)
    await db.flush()
    await _enqueue(db, spec.spec_id, request.title, request.brief, request.acceptance)
    audit.record(
        db,
        actor,
        GENERATE_ACTION,
        target=spec.spec_id,
        payload={"project_id": request.project_id, "model": request.model, "draft": True},
        detail=audit.detail(model=request.model, draft=True),
    )
    await announce(db, spec, None)
    return spec


async def request_generation(
    db: AsyncSession,
    actor: Principal,
    task_id: str,
    *,
    model: str,
    replace_edits: bool,
    settings: Settings,
) -> ExecutionSpec:
    """Queue a (re)generation of the task's spec (the caller commits). The
    current spec stays until the new one is done; a failed one leaves it.

    Raises:
        Forbidden: not the operator, nor a session allowed by
            ``_check_may_generate``.
        Conflict: AI is off (``ai_off``), a generation of this task is open
            (``spec_generating``), or the current spec holds the owner's
            edits and ``replace_edits`` is false (``spec_edited``).
        Unprocessable: the model is not offered (``unknown_model``).
        NotFound: no such task.
        TooManyRequests: over the hourly limit (``spec_rate_limited``).
    """
    if actor.kind not in ("human", "session"):
        raise Forbidden("only the operator or a session generates execution specs")
    _check_model(settings, model)
    # The task's lock makes "is one open? then add one" a single step.
    task = await board_tasks.lock_task(db, task_id)
    await _check_may_generate(db, actor, task)
    await _check_rate(db, actor, settings)
    await fail_stale(db, task_id=task_id)
    if await store.open_generation(db, task_id) is not None:
        raise Conflict(GENERATING, code="spec_generating")
    now_current = await store.current(db, task_id)
    if now_current is not None and now_current.edited_at is not None and not replace_edits:
        raise Conflict(EDITED, code="spec_edited")
    spec = _new_row(
        actor,
        task_id=task.task_id,
        project_id=task.project_id,
        model=model,
        sha=inputs_sha(task.title, task.brief, task.acceptance),
    )
    db.add(spec)
    await db.flush()
    await _enqueue(db, spec.spec_id, task.title, task.brief, task.acceptance)
    audit.record(
        db,
        actor,
        GENERATE_ACTION,
        target=task_id,
        payload={"spec_id": spec.spec_id, "model": model, "replace_edits": replace_edits},
        detail=audit.detail(model=model, replace_edits=replace_edits),
    )
    await board_tasks.announce(db, task)
    return spec


def _new_row(
    actor: Principal, *, task_id: str | None, project_id: str | None, model: str, sha: str
) -> ExecutionSpec:
    return ExecutionSpec(
        spec_id=new_id(),
        task_id=task_id,
        project_id=project_id,
        is_current=False,
        status=SpecStatus.QUEUED.value,
        model=model,
        inputs_sha=sha,
        approach=[],
        tests=[],
        risks=[],
        open_questions=[],
        sources=[],
        created_at=utcnow(),
        created_by_kind=actor.kind,
        created_by_id=actor.id,
    )


async def _enqueue(
    db: AsyncSession, spec_id: str, title: str, brief: str, acceptance: str | None
) -> None:
    # The text travels with the job: a draft has no task row to read it
    # from, and the job reads exactly what inputs_sha was computed over.
    await enqueue(
        db,
        GENERATE_JOB,
        {"spec_id": spec_id, "title": title, "brief": brief, "acceptance": acceptance},
        dedupe_key=f"{GENERATE_JOB}:{spec_id}",
        # No retry: a failed generation says so, and the operator asks again.
        max_attempts=1,
    )


def _is_open() -> ColumnElement[bool]:
    return ExecutionSpec.status.in_(OPEN_STATUSES)


async def fail_stale(db: AsyncSession, *, task_id: str | None = None) -> int:
    """Fail the lost generations (of one task, or all); returns how many.

    Lost: the worker gave up on its job (it died or was restarted on the
    last attempt), or no progress for ``STALE_AFTER`` (the last progress is
    ``started_at``, else ``created_at``) and no open job, which covers a job
    row that is gone. While its job waits or runs, a generation is only slow."""
    now = utcnow()
    last_progress = func.coalesce(ExecutionSpec.started_at, ExecutionSpec.created_at)
    own_job = Job.payload["spec_id"].astext == ExecutionSpec.spec_id
    given_up = exists().where(Job.kind == GENERATE_JOB, own_job, Job.failed_at.is_not(None))
    abandoned = and_(last_progress < now - STALE_AFTER, ~is_open(GENERATE_JOB, own_job))
    statement = update(ExecutionSpec).where(_is_open(), or_(abandoned, given_up))
    if task_id is not None:
        statement = statement.where(ExecutionSpec.task_id == task_id)
    failed = (
        await db.execute(
            statement.values(
                status=SpecStatus.FAILED.value, error=STALE_ERROR, finished_at=now
            ).returning(ExecutionSpec.spec_id, ExecutionSpec.task_id)
        )
    ).all()
    if task_id is None:
        await _announce_rows(db, [(spec_id, owner) for spec_id, owner in failed])
    return len(failed)


async def _announce_rows(db: AsyncSession, rows: list[tuple[str, str | None]]) -> None:
    task_ids = sorted({owner for _, owner in rows if owner is not None})
    tasks = (await db.scalars(select(Task).where(Task.task_id.in_(task_ids)))).all()
    for task in tasks:
        await board_tasks.announce(db, task)
    for spec_id, owner in rows:
        if owner is None:
            await notify(db, "task_spec", {"spec_id": spec_id, "status": SpecStatus.FAILED.value})


async def delete_old_drafts(db: AsyncSession) -> int:
    """Delete the drafts nobody attached within ``DRAFT_TTL``; returns how many."""
    deleted = await db.execute(
        delete(ExecutionSpec)
        .where(
            ExecutionSpec.task_id.is_(None), ExecutionSpec.created_at < utcnow() - store.DRAFT_TTL
        )
        .returning(ExecutionSpec.spec_id)
    )
    # nosemgrep: len-all-count -- counts RETURNING rows
    return len(deleted.all())


# --- reading, editing, deleting -----------------------------------------------------------


async def get_spec(db: AsyncSession, spec_id: str) -> ExecutionSpec:
    spec = await db.get(ExecutionSpec, spec_id, populate_existing=True)
    if spec is None:
        raise NotFound(f"no spec {spec_id!r}")
    return spec


async def lock_spec(db: AsyncSession, spec_id: str) -> tuple[ExecutionSpec | None, Task | None]:
    """The spec and its task (None for a draft), both locked: the task
    first, as every board writer does."""
    task_id = await db.scalar(select(ExecutionSpec.task_id).where(ExecutionSpec.spec_id == spec_id))
    task = None if task_id is None else await board_tasks.lock_task(db, task_id)
    spec = await store.locked(db, spec_id)
    return spec, task


async def edit_spec(
    db: AsyncSession, actor: Principal, spec_id: str, edit: SpecEdit
) -> ExecutionSpec:
    """The owner rewrites the spec's content (the caller commits).

    Raises:
        Forbidden: not the operator.
        NotFound: no such spec.
        Conflict: the spec is not done, or not the task's current one
            (``spec_not_editable``); a generation of its task is open
            (``spec_generating``: the new spec would drop the edit).
    """
    _check_human(actor)
    spec, task = await lock_spec(db, spec_id)
    if spec is None:
        raise NotFound(f"no spec {spec_id!r}")
    if spec.task_id != (task.task_id if task else None):
        # A draft attached between the two reads: its task was not locked.
        raise Conflict("the spec changed meanwhile; reload it", code="spec_not_editable")
    if spec.status != SpecStatus.DONE or (task is not None and not spec.is_current):
        raise Conflict(NOT_EDITABLE, code="spec_not_editable")
    if task is not None and await store.open_generation(db, task.task_id) is not None:
        raise Conflict(GENERATING, code="spec_generating")
    fill(spec, edit)
    spec.edited_at = utcnow()
    spec.edited_by_id = actor.id
    audit.record(
        db,
        actor,
        "task.spec_edit",
        target=spec.spec_id,
        payload={
            "task_id": spec.task_id,
            "complexity": spec.complexity,
            "model": spec.model,
            **store.counts(spec),
        },
        # Sizes, never the spec's text.
        detail=audit.detail(complexity=spec.complexity, **store.counts(spec)),
    )
    await announce(db, spec, task)
    return spec


def fill(spec: ExecutionSpec, content: SpecEdit) -> None:
    """Write the owner-editable fields (a generation's or the owner's)."""
    spec.complexity = content.complexity
    spec.complexity_reason = content.complexity_reason
    # Derived, never chosen: the panel shows the model of this tier.
    spec.model_tier = tier_for(content.complexity)
    spec.approach = list(content.approach)
    spec.tests = list(content.tests)
    spec.risks = list(content.risks)
    spec.open_questions = list(content.open_questions)


async def demote_current(db: AsyncSession, task_id: str) -> None:
    """The task's current spec stops being current (before another becomes
    current: the unique index allows one)."""
    await db.execute(
        update(ExecutionSpec)
        .where(ExecutionSpec.task_id == task_id, ExecutionSpec.is_current)
        .values(is_current=False)
    )


async def delete_task_spec(db: AsyncSession, actor: Principal, task_id: str) -> None:
    """Remove the task's spec: the current one, its earlier generations and
    an open one (whose job then finds nothing to do). Idempotent.

    Raises:
        Forbidden: not the operator.
        NotFound: no such task.
    """
    _check_human(actor)
    task = await board_tasks.lock_task(db, task_id)
    deleted = (
        await db.execute(
            delete(ExecutionSpec)
            .where(ExecutionSpec.task_id == task_id)
            .returning(ExecutionSpec.spec_id)
        )
    ).all()
    if not deleted:
        return
    audit.record(
        db,
        actor,
        "task.spec_delete",
        target=task_id,
        payload={"generations": len(deleted)},
        detail=audit.detail(generations=len(deleted)),
    )
    await board_tasks.announce(db, task)


async def announce(db: AsyncSession, spec: ExecutionSpec, task: Task | None) -> None:
    """Tell open panels the spec changed, once the transaction commits."""
    if task is not None:
        await board_tasks.announce(db, task)
        return
    await notify(db, "task_spec", {"spec_id": spec.spec_id, "status": spec.status})
