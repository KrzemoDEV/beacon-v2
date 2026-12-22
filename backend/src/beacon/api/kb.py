"""The KB link's panel API (all routes need the panel login).

* ``GET /kb/status``: is the KB link on, and how did the last poll go.
* ``GET /kb/validate?path=``: what the KB has at a path, before it is saved
  as a project's ``kb_path``.
* ``GET /kb/mcp-setup``: the commands that connect a machine's agents to the
  KB's own MCP server (null when ``BEACON_KB_MCP_URL`` is unset).
* ``GET /projects/{slug}/decisions/{seq}/adr-preview``: the ADR page that
  accepting a decision would create (the accept dialog shows it).
* ``POST /kb/adr-requests/{id}/retry``: try a failed ADR page again.
* ``POST /kb/adr-requests/{id}/draft`` (202): a model drafts the ADR;
  ``GET`` reads the draft, ``PUT`` saves the operator's edit;
  ``POST /kb/adr-requests/{id}/publish``: create the page from the draft or
  from the template (decision #47, ``kb.adr_drafts``).
* ``GET /projects/{slug}/kb``: the project's KB card (ADRs, canonical
  pages, Beacon's own pages and their state, ADR requests).
* ``POST /kb/writes/{id}/resolve``: Overwrite / Detach / Resume a page
  Beacon stopped writing.
"""

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.clock import utcnow
from beacon.errors import BadGateway, Conflict, NotFound, Unprocessable
from beacon.kb import adr, adr_drafts, jobs, knowledge, link, panel_url, resolve, writes
from beacon.kb.adr_content import AdrDraftContent, AdrSource
from beacon.kb.base import KbError, KnowledgeBase, modified_at
from beacon.kb.mcp_setup import KbMcpSetup, kb_mcp_setup
from beacon.ledger import queries
from beacon.models import (
    KbAdrDraft,
    KbAdrRequest,
    KbPage,
    KbSyncState,
    KbWrite,
    LedgerEntry,
    Project,
)

# The states of ``KB_ADR_STATES``, for the list filter.
AdrState = Literal["awaiting_draft", "generating", "drafted", "pending", "created", "failed"]
ADR_LIST_LIMIT = 200

router = APIRouter(tags=["kb"], dependencies=[CurrentUser])


def get_kb(request: Request) -> KnowledgeBase | None:
    """The app's KB adapter (None when the KB link is off). Built once in
    ``create_app``; tests replace ``app.state.kb`` with a fake."""
    kb: KnowledgeBase | None = request.app.state.kb
    return kb


Kb = Annotated[KnowledgeBase | None, Depends(get_kb)]


class KbStatus(BaseModel):
    enabled: bool
    writes_enabled: bool
    search_enabled: bool
    # "silverbullet" or "folder"; None when off.
    adapter: str | None
    # The KB's web UI, for links (None: show paths as text).
    browse_url: str | None
    last_poll_at: datetime | None
    last_ok_at: datetime | None
    last_error: str | None
    pages_total: int
    pages_indexed: int


@router.get("/kb/status", response_model=KbStatus)
async def kb_status(db: Db, settings: SettingsDep, kb: Kb) -> KbStatus:
    state = await db.get(KbSyncState, 1)
    return KbStatus(
        enabled=kb is not None,
        writes_enabled=kb is not None and kb.writable,
        search_enabled=settings.kb_search_url is not None,
        adapter=kb.adapter if kb is not None else None,
        browse_url=settings.kb_browse_url,
        last_poll_at=state.last_poll_at if state else None,
        last_ok_at=state.last_ok_at if state else None,
        last_error=state.last_error if state else None,
        pages_total=state.pages_total if state else 0,
        pages_indexed=state.pages_indexed if state else 0,
    )


@router.get("/kb/mcp-setup", response_model=KbMcpSetup | None)
async def mcp_setup(settings: SettingsDep) -> KbMcpSetup | None:
    """For the Machines page: commands only, the token stays in 1Password."""
    return kb_mcp_setup(settings)


class PathCheckOut(BaseModel):
    path: str
    exists: bool
    pages: int
    has_decisions: bool
    template_path: str | None
    overlaps: list[str]


@router.get("/kb/validate", response_model=PathCheckOut)
async def kb_validate(
    db: Db,
    kb: Kb,
    path: Annotated[UrlText, Query(max_length=200)],
    project: Annotated[UrlText | None, Query(max_length=200, description="slug to ignore")] = None,
) -> PathCheckOut:
    """What the KB has under ``path``; 409 when the KB link is off."""
    except_project = None
    if project is not None:
        except_project = (await projects.get_by_slug(db, project)).project_id
    check = await link.inspect_path(db, kb, path, except_project=except_project)
    return PathCheckOut(
        path=check.path,
        exists=check.exists,
        pages=check.pages,
        has_decisions=check.has_decisions,
        template_path=check.template_path,
        overlaps=check.overlaps,
    )


class AdrPreview(BaseModel):
    # Where the page would be created (the number is the next free one now;
    # the job takes a fresh one when it runs).
    path: str
    number: int
    template_path: str | None
    markdown: str
    # The ADR page of the decision accepting this one would replace (the new
    # page names it; Beacon never edits the old one). None: nothing to name.
    supersedes_kb_ref: str | None


@router.get("/projects/{slug}/decisions/{seq}/adr-preview", response_model=AdrPreview)
async def adr_preview(slug: UrlText, seq: int, db: Db, kb: Kb, settings: SettingsDep) -> AdrPreview:
    """The ADR page accepting decision ``seq`` would create (409 when the KB
    link is off, the project has no KB path, or the entry is private)."""
    kb = link.require_kb(kb)
    project = await projects.get_by_slug(db, slug)
    if project.kb_path is None:
        raise Conflict(f"project {slug!r} has no KB path")
    # The panel reads the private one too, so it can say why there is no page.
    found = await queries.entries_by_seq(db, project.project_id, [seq], include_private=True)
    entry = found.get(seq)
    if entry is None or entry.type not in ("decision", "convention"):
        raise NotFound(f"no decision #{seq} in {slug!r}")
    if entry.visibility == "private":
        raise Conflict("private decisions never go to the KB")
    supersedes = await adr.superseded_by_accepting(db, project.project_id, entry)
    # End the read before the KB is asked (nothing was written; the rows
    # read stay loaded): a project delete's DDL waits for every open
    # transaction that has read ``projects`` or the ledger.
    await db.commit()
    try:
        draft = await adr.draft(
            kb,
            project,
            entry,
            None,
            today=utcnow().date(),
            panel_url=panel_url(settings),
            supersedes_ref=supersedes,
        )
    except KbError as exc:
        raise BadGateway(f"the KB could not be read: {exc}") from None
    return AdrPreview(
        path=draft.path,
        number=draft.number,
        template_path=draft.template_path,
        markdown=draft.text,
        supersedes_kb_ref=supersedes,
    )


class AdrRequestOut(BaseModel):
    id: int
    ledger_seq: int
    entry_id: str
    subject: str
    # awaiting_draft, generating, drafted (the operator reviews), pending,
    # created, failed.
    state: str
    # What renders the page once pending: "model" (the reviewed draft) or
    # "template"; None while no choice was made.
    generator: str | None
    attempts: int
    adr_number: int | None
    kb_ref: str | None
    error: str | None
    created_at: datetime
    done_at: datetime | None


def adr_request_out(row: KbAdrRequest) -> AdrRequestOut:
    return AdrRequestOut(
        id=row.id,
        ledger_seq=row.ledger_seq,
        entry_id=row.entry_id,
        subject=row.subject,
        state=row.state,
        generator=row.generator,
        attempts=row.attempts,
        adr_number=row.adr_number,
        kb_ref=row.kb_ref,
        error=row.error,
        created_at=row.created_at,
        done_at=row.done_at,
    )


@router.post("/kb/adr-requests/{request_id}/retry", response_model=AdrRequestOut)
async def retry_adr_request(request_id: int, db: Db, actor: HumanPrincipal) -> AdrRequestOut:
    row = await adr.retry(db, request_id, actor, now=utcnow())
    await db.commit()
    return adr_request_out(row)


class AdrRequestListItem(BaseModel):
    request: AdrRequestOut
    project_slug: str
    project_name: str
    # The accepted decision's summary (agent text: show it as text).
    summary: str


@router.get("/kb/adr-requests", response_model=list[AdrRequestListItem])
async def list_adr_requests(
    db: Db,
    state: Annotated[list[AdrState] | None, Query()] = None,
) -> list[AdrRequestListItem]:
    """ADR requests of active projects, newest first, optionally only in
    the given ``state``s (repeat the parameter)."""
    statement = (
        select(KbAdrRequest, Project.slug, Project.name, LedgerEntry.summary)
        .join(Project, Project.project_id == KbAdrRequest.project_id)
        .join(
            LedgerEntry,
            (LedgerEntry.project_id == KbAdrRequest.project_id)
            & (LedgerEntry.seq == KbAdrRequest.ledger_seq),
        )
        .where(Project.archived_at.is_(None))
        .order_by(KbAdrRequest.id.desc())
        .limit(ADR_LIST_LIMIT)
    )
    if state:
        statement = statement.where(KbAdrRequest.state.in_(state))
    rows = (await db.execute(statement)).all()
    return [
        AdrRequestListItem(
            request=adr_request_out(row), project_slug=slug, project_name=name, summary=summary
        )
        for row, slug, name, summary in rows
    ]


class AdrGenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    # The pull request the decision was implemented in, when Beacon cannot
    # find it; or a commit range "base...head". At most one.
    pull: int | None = Field(default=None, ge=1)
    compare: str | None = Field(default=None, max_length=200, pattern=r"^[\w./-]+\.\.\.[\w./-]+$")
    # Confirm that the new draft replaces the operator's edits.
    replace_edits: bool = False


class AdrDraftOut(BaseModel):
    id: int
    # generating, done, failed.
    status: str
    model: str
    content: AdrDraftContent | None
    edited: bool
    sources: list[AdrSource]
    repo: str | None
    pull_number: int | None
    head_sha: str | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class AdrDraftView(BaseModel):
    request: AdrRequestOut
    # The draft Publish uses (done); None before the first one.
    current: AdrDraftOut | None
    # The newest generation when it is not the current one: open, or failed
    # (its error says why).
    latest: AdrDraftOut | None
    # The pull request moved on since the current draft was written.
    stale: bool


class AdrPublishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_template: bool = False


def _draft_out(row: KbAdrDraft) -> AdrDraftOut:
    return AdrDraftOut(
        id=row.id,
        status=row.status,
        model=row.model,
        content=None if row.content is None else AdrDraftContent.model_validate(row.content),
        edited=row.edited,
        sources=[AdrSource.model_validate(source) for source in row.sources],
        repo=row.repo,
        pull_number=row.pull_number,
        head_sha=row.head_sha,
        error=row.error,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


async def _draft_view(db: AsyncSession, request: KbAdrRequest) -> AdrDraftView:
    current = await adr_drafts.current(db, request.id)
    latest = await adr_drafts.latest(db, request.id)
    return AdrDraftView(
        request=adr_request_out(request),
        current=None if current is None else _draft_out(current),
        latest=None if latest is None or latest is current else _draft_out(latest),
        stale=current is not None and await adr_drafts.is_stale(db, current),
    )


async def _request(db: AsyncSession, request_id: int) -> KbAdrRequest:
    row = await db.get(KbAdrRequest, request_id, populate_existing=True)
    if row is None:
        raise NotFound(f"no ADR request {request_id}")
    return row


@router.post(
    "/kb/adr-requests/{request_id}/draft",
    response_model=AdrDraftView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_adr_draft(
    request_id: int, body: AdrGenerateIn, db: Db, actor: HumanPrincipal, settings: SettingsDep
) -> AdrDraftView:
    """Queue a model's draft (409 `ai_off`, `adr_generating`, `adr_edited`,
    `adr_not_draftable`; 422 `unknown_model`; 429 `adr_rate_limited`)."""
    if body.pull is not None and body.compare is not None:
        raise Unprocessable("name a pull request or a commit range, not both")
    await adr_drafts.request_generation(
        db,
        actor,
        request_id,
        model=body.model,
        pull=body.pull,
        compare=body.compare,
        replace_edits=body.replace_edits,
        settings=settings,
    )
    await db.commit()
    return await _draft_view(db, await _request(db, request_id))


@router.get("/kb/adr-requests/{request_id}/draft", response_model=AdrDraftView)
async def get_adr_draft(request_id: int, db: Db) -> AdrDraftView:
    return await _draft_view(db, await _request(db, request_id))


@router.put("/kb/adr-requests/{request_id}/draft", response_model=AdrDraftView)
async def edit_adr_draft(
    request_id: int, body: AdrDraftContent, db: Db, actor: HumanPrincipal
) -> AdrDraftView:
    """Save the operator's edit of the current draft (409 `adr_generating`,
    `adr_not_editable`; 422 over the caps)."""
    await adr_drafts.edit(db, actor, request_id, body)
    await db.commit()
    return await _draft_view(db, await _request(db, request_id))


@router.post("/kb/adr-requests/{request_id}/publish", response_model=AdrRequestOut)
async def publish_adr(
    request_id: int, body: AdrPublishIn, db: Db, actor: HumanPrincipal
) -> AdrRequestOut:
    """Create the page from the current draft or, with `from_template`, from
    the template alone (409 `adr_generating`, `adr_not_publishable`)."""
    row = await adr_drafts.publish(
        db, actor, request_id, from_template=body.from_template, now=utcnow()
    )
    await db.commit()
    return adr_request_out(row)


class KbPageOut(BaseModel):
    path: str
    title: str | None
    adr_number: int | None
    status: str | None


class KbWriteOut(BaseModel):
    id: int
    path: str
    kind: str
    day: date | None
    state: str
    written_at: datetime | None
    conflict_at: datetime | None
    # Set in ``conflict`` state: someone else "edited" or "deleted" the page.
    conflict_reason: writes.ConflictReason | None
    # When that edit happened, as the KB reports it (``conflict_at`` is when
    # Beacon noticed). None until the poller has listed the edited page.
    edited_at: datetime | None
    # When ``state`` last changed (conflict, error, detached, resumed...).
    state_changed_at: datetime | None
    last_error: str | None
    # Entries the last render left out because they looked like secrets.
    withheld_count: int
    # ``private`` ledger entries the last render left out (a count only).
    private_left_out: int


class ProjectKb(BaseModel):
    kb_path: str | None
    enabled: bool
    writes_enabled: bool
    browse_url: str | None
    last_poll_at: datetime | None
    adrs: list[KbPageOut]
    canonical: list[KbPageOut]
    # Beacon's own pages: the digest, then the newest daily logs (and every
    # page that needs a human); ``owned_total`` counts them all.
    owned: list[KbWriteOut]
    owned_total: int
    adr_requests: list[AdrRequestOut]


# Daily logs pile up (one a day); the card shows the newest few and every
# page that needs a human.
OWNED_SHOWN = 10
REQUESTS_SHOWN = 20


def kb_write_out(row: KbWrite, edited_at: datetime | None = None) -> KbWriteOut:
    return KbWriteOut(
        id=row.id,
        path=row.path,
        kind=row.kind,
        day=row.day,
        state=row.state,
        written_at=row.written_at,
        conflict_at=row.conflict_at,
        conflict_reason=writes.conflict_reason(row.conflict_reason),
        edited_at=edited_at,
        state_changed_at=row.state_changed_at,
        last_error=row.last_error,
        withheld_count=row.withheld_count,
        private_left_out=row.private_left_out,
    )


async def kb_writes_out(db: AsyncSession, rows: list[KbWrite]) -> list[KbWriteOut]:
    """``kb_write_out`` for each row, with ``edited_at`` for the pages someone
    edited: the ``kb_pages`` time of the page, once the poller has seen a time
    other than Beacon's own write (until then the edit's time is unknown)."""
    edited = {row.path: row for row in rows if row.conflict_reason == "edited"}
    times: dict[str, datetime] = {}
    if edited:
        listed = await db.execute(
            select(KbPage.path, KbPage.last_modified).where(
                KbPage.path.in_(edited), KbPage.deleted_at.is_(None)
            )
        )
        for path, last_modified in listed:
            if last_modified != edited[path].recorded_last_modified:
                times[path] = modified_at(last_modified)
    return [kb_write_out(row, times.get(row.path)) for row in rows]


class KbRefreshOut(BaseModel):
    # False: a re-read is already waiting or running; this click added nothing.
    queued: bool
    # The re-read succeeded once ``KbStatus.last_ok_at`` is at or after this;
    # a ``last_poll_at`` at or after it with an older ``last_ok_at`` is a
    # failed read (``KbStatus.last_error``).
    requested_at: datetime


@router.post(
    "/projects/{slug}/kb/refresh", response_model=KbRefreshOut, status_code=status.HTTP_202_ACCEPTED
)
async def refresh_kb(slug: UrlText, db: Db, kb: Kb, actor: HumanPrincipal) -> KbRefreshOut:
    """Re-read the KB now instead of at the next minute (409 `kb_off`,
    `kb_no_path` or `project_archived`). Clicking again while a poll is
    waiting or running adds nothing, so polls never stack; after it has
    finished, a click queues a new one."""
    project = await projects.get_by_slug(db, slug)
    now = utcnow()
    queued = await jobs.refresh(db, kb, actor, project, now=now)
    await db.commit()
    return KbRefreshOut(queued=queued, requested_at=now)


@router.get("/projects/{slug}/kb", response_model=ProjectKb)
async def project_kb(slug: UrlText, db: Db, kb: Kb, settings: SettingsDep) -> ProjectKb:
    project = await projects.get_by_slug(db, slug)
    adrs, canonical = await knowledge.pages(db, project.project_id)
    owned = list(
        await db.scalars(
            select(KbWrite)
            .where(KbWrite.project_id == project.project_id)
            # Digest first, then logs newest first.
            .order_by(KbWrite.day.desc().nulls_first(), KbWrite.id)
        )
    )
    needs_human = [row for row in owned if row.state not in ("ok", "frozen")]
    shown = owned[:OWNED_SHOWN] + [row for row in needs_human if row not in owned[:OWNED_SHOWN]]
    requests = await db.scalars(
        select(KbAdrRequest)
        .where(KbAdrRequest.project_id == project.project_id)
        .order_by(KbAdrRequest.id.desc())
        .limit(REQUESTS_SHOWN)
    )
    state = await db.get(KbSyncState, 1)
    return ProjectKb(
        kb_path=project.kb_path,
        enabled=kb is not None,
        writes_enabled=kb is not None and kb.writable,
        browse_url=settings.kb_browse_url,
        last_poll_at=state.last_poll_at if state else None,
        adrs=[_page_out(row) for row in adrs],
        canonical=[_page_out(row) for row in canonical],
        owned=await kb_writes_out(db, shown),
        owned_total=len(owned),
        adr_requests=[adr_request_out(row) for row in requests],
    )


def _page_out(row: KbPage) -> KbPageOut:
    return KbPageOut(path=row.path, title=row.title, adr_number=row.adr_number, status=row.status)


class ResolveIn(BaseModel):
    action: resolve.Action


@router.post("/kb/writes/{write_id}/resolve", response_model=KbWriteOut)
async def resolve_write(
    write_id: int,
    body: ResolveIn,
    db: Db,
    kb: Kb,
    actor: HumanPrincipal,
    settings: SettingsDep,
) -> KbWriteOut:
    """Overwrite, detach or resume a Beacon page (409 when the KB link is off
    or the page is not in a state the action applies to)."""
    kb = link.require_kb(kb)
    row = await resolve.resolve(
        db, kb, write_id, body.action, actor, now=utcnow(), settings=settings
    )
    await db.commit()
    [out] = await kb_writes_out(db, [row])
    return out
