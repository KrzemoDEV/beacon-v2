"""Accepting a decision creates its ADR page (ADR-042 §3): the request, the
job and its retries. Naming and rendering the page, which touch no
database, are in ``adr_render``.

When the panel user accepts a proposed decision in a project with a KB
space, the acceptance (same transaction) records a ``kb_adr_requests`` row,
unique per decision, and queues ``kb.create_adr``. The job:

1. lists the KB and takes the next free number in ``<kb_path>/30-Decisions/``
   (highest ``ADR-NNN`` + 1, at least three digits), copying the separator
   and slug style of the project's newest ADR (``ADR-021_Title`` or
   ``ADR-042-slug``);
2. renders the page from the project's template, first found of
   ``<kb_path>/_templates/decision``, ``<kb_path>/30-Decisions/_TEMPLATE_Decision``
   and a built-in one: the template's nested ``frontmatter:`` map becomes
   the page's front matter (``ADR-XXX`` -> the number, ``${date.today()}``
   -> today, ``status: accepted``), ``|^|`` and ``{{...}}`` become the
   title, and the decision's content goes under ``## Context`` and
   ``## Decision`` (other sections stay as the template has them); a
   ``## Ledger entries`` list is appended;
3. **creates** the page: the adapter checks it does not exist right before
   writing. If the number was taken meanwhile, it re-lists and takes the
   next one. Beacon never edits the page afterwards: from now on the KB page
   is the truth;
4. stores ``kb_ref`` on the request and in the ledger's compacted view.

When the acceptance replaces a decision that was in force (and not
retracted), the request records that entry (``supersedes_entry_id``, read at
acceptance: by the time the job runs the compacted view has moved on). The
job looks up that entry's ADR page when it renders the new one, so a page
created meanwhile is found, and the new page says ``Supersedes: [[<old
page>]]`` under ``## Decision`` (``supersedes_ref`` keeps what it named).
The old page is left as it is: marking it superseded is the human's edit.

A failure is retried with growing delays; after ``MAX_ATTEMPTS`` the
request is ``failed`` and the panel offers Retry. Retrying never creates a
second page: the request is unique per decision, and a page left by an
attempt that crashed after writing is found by its ``beacon-entry`` marker.

``private`` decisions never get a page.

**Drafts (decision #47).** With AI on (``BEACON_AI_BASE_URL`` set) the
acceptance records the request as ``awaiting_draft`` and queues nothing: the
operator generates a draft (``adr_drafts``), reviews it, and publishes it or
publishes from the template. Publishing makes the request ``pending`` with a
``generator``; for ``model`` the job renders from the stored draft, so a
retry never asks the model again. With AI off the request starts
``pending`` from the template, as before.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import ColumnElement, SQLColumnExpression, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, config
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.errors import Conflict, NotFound
from beacon.kb import adr_render, events, frontmatter, guard, paths, writes
from beacon.kb.adr_content import AdrDraftContent
from beacon.kb.base import KbConflict, KbError, KnowledgeBase
from beacon.ledger import append, queries, review
from beacon.ledger.queries import Entry
from beacon.ledger.schema import DECIDABLE
from beacon.models import (
    KbAdrDraft,
    KbAdrRequest,
    LedgerCurrent,
    LedgerEntry,
    LedgerRetracted,
    Project,
)
from beacon.worker import jobs

log = logging.getLogger(__name__)

JOB = "kb.create_adr"
MAX_ATTEMPTS = 5
# How many numbers to try when pages keep appearing under our feet.
NUMBER_TRIES = 5
# How many of the newest ADRs a retry reads to find its own earlier page.
MARKER_CHECK = 3
# Every verdict, whatever its seq (``queries.verdicts`` takes an upper bound).
_ANY_SEQ = 2**63 - 1


# --- the acceptance listener -------------------------------------------------------------


@review.on_accepted
async def request_adr(db: AsyncSession, project: Project, accepted: Entry) -> None:
    """Record the ADR to create (database only: this runs inside the
    acceptance). Nothing for an unlinked project or a private decision.
    With AI on the request waits for the operator's draft; with AI off
    the page is queued from the template."""
    if project.kb_path is None or accepted.visibility == "private" or accepted.subject is None:
        return
    supersedes_entry_id = await _in_force_before(db, project.project_id, accepted)
    drafts = config.get_settings().ai_enabled
    state = "awaiting_draft" if drafts else "pending"
    request_id = await db.scalar(
        insert(KbAdrRequest)
        .values(
            project_id=project.project_id,
            ledger_seq=accepted.seq,
            entry_id=accepted.id,
            supersedes_entry_id=supersedes_entry_id,
            subject=accepted.subject,
            state=state,
            generator=None if drafts else "template",
            attempts=0,
            created_at=accepted.recorded_at,
        )
        # Unique per decision: accepting twice (it cannot happen through the
        # review queue, but a retried request could) queues one page.
        .on_conflict_do_nothing(index_elements=["project_id", "ledger_seq"])
        .returning(KbAdrRequest.id)
    )
    if request_id is None:
        return
    # Open panels list the new request ("ADRs to write", the project's KB card): the
    # acceptance's own ``ledger`` frame does not reach the KB queries.
    await events.announce_adr_draft(
        db, project_id=project.project_id, request_id=request_id, state=state
    )
    if not drafts:
        await enqueue(db, request_id, "first")


async def _in_force_before(db: AsyncSession, project_id: str, accepted: Entry) -> str | None:
    """The accepted entry that was in force on ``accepted``'s subject just
    before it. The acceptance has moved the compacted view's slot already,
    so this reads the log: the slot holds the newest accepted entry and is
    cleared when that entry is retracted, so the newest earlier acceptance
    is the one in force unless it was retracted (then nothing was)."""
    previous = await db.execute(
        select(LedgerEntry.id, _retracted(project_id, LedgerEntry.id))
        .where(
            LedgerEntry.project_id == project_id,
            LedgerEntry.subject == accepted.subject,
            LedgerEntry.type.in_(DECIDABLE),
            LedgerEntry.status == "accepted",
            LedgerEntry.seq < accepted.seq,
        )
        .order_by(LedgerEntry.seq.desc())
        .limit(1)
    )
    row = previous.first()
    if row is None or row.retracted:
        return None
    entry_id: str = row.id
    return entry_id


def _retracted(project_id: str, entry_id: str | SQLColumnExpression[str]) -> ColumnElement[bool]:
    """Whether the entry was retracted, as a column named ``retracted``."""
    return (
        exists()
        .where(LedgerRetracted.project_id == project_id, LedgerRetracted.entry_id == entry_id)
        .label("retracted")
    )


async def adr_page_of(db: AsyncSession, project_id: str, entry_id: str | None) -> str | None:
    """The ADR page Beacon created for the accepted entry ``entry_id``, while
    that entry is not retracted. None while its request is still pending."""
    if entry_id is None:
        return None
    found = await db.execute(
        select(KbAdrRequest.kb_ref, _retracted(project_id, entry_id)).where(
            KbAdrRequest.project_id == project_id, KbAdrRequest.entry_id == entry_id
        )
    )
    row = found.first()
    if row is None or row.retracted:
        return None
    kb_ref: str | None = row.kb_ref
    return kb_ref


async def superseded_by_accepting(db: AsyncSession, project_id: str, entry: Entry) -> str | None:
    """The ADR page accepting the proposal ``entry`` now would replace: the
    page of the decision in force on its subject. None once the proposal has
    a verdict (or ``entry`` is not a proposal): there is nothing left to
    accept, and the accepted slot may hold the entry's own decision."""
    if entry.status != "proposed" or entry.subject is None:
        return None
    if await queries.verdicts(
        db,
        project_id,
        [entry.id],
        include_private=True,
        up_to_seq=_ANY_SEQ,
        include_hidden=True,
    ):
        return None
    current = await db.get(LedgerCurrent, (project_id, entry.subject))
    return await adr_page_of(db, project_id, current.accepted_entry_id if current else None)


async def enqueue(db: AsyncSession, request_id: int, key: str, delay: float = 0) -> None:
    """Queue one attempt. ``key`` makes the job unique, so a request is
    never queued twice for the same attempt."""
    run_after = utcnow() + timedelta(seconds=delay) if delay else None
    await jobs.enqueue(
        db,
        JOB,
        {"request_id": request_id},
        run_after=run_after,
        dedupe_key=f"{JOB}:{request_id}:{key}",
    )


# --- the job ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    path: str
    number: int
    text: str
    template_path: str | None


@dataclass(frozen=True)
class Reviewed:
    """The operator's reviewed draft a page is rendered from."""

    content: AdrDraftContent
    model: str


async def _entries(db: AsyncSession, request: KbAdrRequest) -> tuple[Entry, Entry | None]:
    accepted = (
        await queries.entries_by_seq(
            db, request.project_id, [request.ledger_seq], include_private=False
        )
    ).get(request.ledger_seq)
    if accepted is None or accepted.retracted or accepted.quarantined:
        raise NotFound("the accepted entry is gone, private, retracted or quarantined")
    proposal = None
    if accepted.derived_from:
        proposal = await queries.get_entry(
            db,
            request.project_id,
            accepted.derived_from[0],
            now=accepted.recorded_at,
            include_private=False,
            include_hidden=False,
        )
    return accepted, proposal


async def draft(
    kb: KnowledgeBase,
    project: Project,
    accepted: Entry,
    proposal: Entry | None,
    *,
    today: date,
    panel_url: str | None,
    supersedes_ref: str | None = None,
    page_paths: set[str] | None = None,
    reviewed: Reviewed | None = None,
) -> Draft:
    """The page that would be created now (also the panel's preview), from
    the reviewed draft when there is one, else from the ledger alone."""
    assert project.kb_path is not None
    if page_paths is None:
        page_paths = {meta.path for meta in await kb.list_pages()}
    template_path = paths.find_template(page_paths, project.kb_path)
    template = None
    if template_path is not None:
        page = await kb.read(template_path)
        template = page.text if page is not None else None
    number = adr_render.next_number(page_paths, project.kb_path)
    if reviewed is None:
        content = adr_render.content_of(
            accepted, proposal, today, panel_url, project.slug, supersedes_ref
        )
    else:
        content = adr_render.content_from_draft(
            accepted,
            proposal,
            reviewed.content,
            reviewed.model,
            today,
            panel_url,
            project.slug,
            supersedes_ref,
        )
    path = adr_render.page_path(
        project.kb_path, number, content.title, adr_render.style_of(page_paths, project.kb_path)
    )
    text = adr_render.render(template, number=number, today=today, content=content)
    return Draft(path=path, number=number, text=text, template_path=template_path)


async def _earlier_page(
    kb: KnowledgeBase, page_paths: set[str], kb_path: str, entry_id: str
) -> tuple[str, int] | None:
    """An ADR an earlier, crashed attempt already created for this entry."""
    adrs = adr_render.decision_pages(page_paths, kb_path)
    for number in sorted(adrs, reverse=True)[:MARKER_CHECK]:
        page = await kb.read(adrs[number])
        if page is None:
            continue
        try:
            meta, _ = frontmatter.split(page.text)
        except frontmatter.FrontMatterError:
            continue
        if meta.get(adr_render.MARKER) == entry_id:
            return adrs[number], number
    return None


async def create(
    kb: KnowledgeBase,
    project: Project,
    accepted: Entry,
    proposal: Entry | None,
    *,
    entry_id: str,
    supersedes_ref: str | None,
    today: date,
    panel_url: str | None,
    reviewed: Reviewed | None = None,
) -> tuple[str, int, str | None]:
    """Create the page (KB calls only); returns (path, number, sha256 of
    what was written, or None when an earlier attempt's page was adopted)."""
    assert project.kb_path is not None
    for _ in range(NUMBER_TRIES):
        page_paths = {meta.path for meta in await kb.list_pages()}
        earlier = await _earlier_page(kb, page_paths, project.kb_path, entry_id)
        if earlier is not None:
            return earlier[0], earlier[1], None
        # The listing is passed in, so draft() reads only the template.
        planned = await draft(
            kb,
            project,
            accepted,
            proposal,
            today=today,
            panel_url=panel_url,
            supersedes_ref=supersedes_ref,
            page_paths=page_paths,
            reviewed=reviewed,
        )
        try:
            await kb.create(planned.path, planned.text)
        except KbConflict:
            # The number was taken between the listing and the write (or the
            # read-back differed): list again and take the next one.
            continue
        return planned.path, planned.number, guard.sha256(planned.text.encode())
    raise KbError(f"no free ADR number after {NUMBER_TRIES} tries")


async def run_request(
    db: AsyncSession,
    kb: KnowledgeBase | None,
    request_id: int,
    *,
    now: datetime,
    panel_url: str | None,
) -> KbAdrRequest | None:
    """One attempt at a request (the ``kb.create_adr`` job). The caller
    commits; failures are recorded, never raised, so they commit too.

    Read, then the KB, then write: the read transaction ends before the
    first KB call, so nothing is held while the KB answers (no row lock, no
    read of ``projects`` or the ledger, which a project delete's DDL waits
    for). The request is locked and checked again before the outcome is
    written."""
    request = await db.get(KbAdrRequest, request_id, with_for_update=True)
    if request is None or request.state != "pending":
        return request  # done, failed, or gone: retries are no-ops
    project = await db.get(Project, request.project_id)
    if project is None or project.kb_path is None:
        return await _fail(db, request, "the project has no KB path any more", now)
    if kb is None or not kb.writable:
        return await _fail(db, request, "KB writes are off (BEACON_KB_WRITE_URL is not set)", now)
    try:
        accepted, proposal = await _entries(db, request)
    except NotFound as exc:
        return await _fail(db, request, exc.message, now)
    reviewed = None
    if request.generator == "model":
        # The stored draft, never a new model call: a retry renders the same.
        stored = await db.get(KbAdrDraft, request.draft_id) if request.draft_id else None
        if stored is None or stored.content is None:
            return await _fail(db, request, "the published draft is gone", now)
        reviewed = Reviewed(AdrDraftContent.model_validate(stored.content), stored.model)
    # Looked up now, not at acceptance: the replaced decision's own page may
    # have been created since (two acceptances close together).
    supersedes_ref = await adr_page_of(db, request.project_id, request.supersedes_entry_id)
    entry_id = request.entry_id
    # Nothing is written yet: this only ends the read. The rows read stay
    # loaded (the sessions do not expire them on commit).
    await db.commit()
    failure: KbError | None = None
    try:
        path, number, digest = await create(
            kb,
            project,
            accepted,
            proposal,
            entry_id=entry_id,
            supersedes_ref=supersedes_ref,
            today=now.date(),
            panel_url=panel_url,
            reviewed=reviewed,
        )
    except KbError as exc:
        failure = exc

    request = await db.get(KbAdrRequest, request_id, with_for_update=True, populate_existing=True)
    if request is None or request.state != "pending":
        return request  # deleted with its project, or finished by another attempt
    request.attempts += 1
    if failure is not None:
        request.error = str(failure)[:500]
        if request.attempts >= MAX_ATTEMPTS:
            return await _fail(db, request, request.error, now)
        # 1, 2, 4, 8 minutes.
        delay = 60 * 2 ** (request.attempts - 1)
        await enqueue(db, request.id, f"attempt-{request.attempts + 1}", delay=delay)
        return request

    request.supersedes_ref = supersedes_ref
    request.state = "created"
    request.kb_ref = path
    request.adr_number = number
    request.error = None
    request.done_at = now
    current = await db.get(LedgerCurrent, (request.project_id, request.subject))
    if current is not None and current.accepted_entry_id == request.entry_id:
        await append.set_kb_ref(db, request.project_id, request.subject, path)
    audit.record(
        db,
        writes.WRITER,
        writes.CREATE,
        target=path,
        payload={"adopted": path} if digest is None else None,
        payload_sha256=digest,
        detail=audit.detail(
            "adopted an existing page" if digest is None else None,
            adr=number,
            entry=request.entry_id,
        ),
    )
    await events.announce(db, events.ADR_CREATED, project_id=request.project_id, path=path)
    return request


async def _fail(
    db: AsyncSession, request: KbAdrRequest, reason: str, now: datetime
) -> KbAdrRequest:
    request.state = "failed"
    request.error = reason[:500]
    request.done_at = now
    await events.announce(db, events.ADR_FAILED, project_id=request.project_id)
    return request


async def retry(
    db: AsyncSession, request_id: int, actor: Principal, *, now: datetime
) -> KbAdrRequest:
    """The panel's Retry: a failed request goes back to pending."""
    request = await db.get(KbAdrRequest, request_id, with_for_update=True)
    if request is None:
        raise NotFound(f"no ADR request {request_id}")
    if request.state != "failed":
        raise Conflict(f"the request is {request.state}, not failed")
    request.state = "pending"
    request.attempts = 0
    request.error = None
    request.done_at = None
    # A dedupe key of its own: the earlier attempts' keys are used up.
    await enqueue(db, request.id, f"retry-{int(now.timestamp() * 1000)}")
    audit.record(
        db,
        actor,
        writes.RESOLVE,
        target=f"adr-request:{request.id}",
        payload="retry",
        detail=audit.detail(action="retry", entry=request.entry_id),
    )
    return request
