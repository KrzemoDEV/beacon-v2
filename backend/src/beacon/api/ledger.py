"""The agent ledger's REST API: the source of truth that the CLI, the MCP
tools and the panel all use.

Two principals reach it:

* **S**, a session: ``Authorization: Bearer bm_…`` (an enrolled machine's
  token) plus the session id, in the ``X-Beacon-Session`` header or the
  ``session_id`` query parameter. The session must have been reported by
  that same machine. It acts on its own session's project only (403 for
  any other), and only sees ``shared`` entries, never ``private`` ones.
* **H**, the panel user (login cookie), who sees everything, with
  retracted and quarantined entries flagged rather than hidden.

v1 HMAC ingest tokens are refused: they are bound to one session for
``POST /events`` and open no other door.

Routes under ``/api/projects/{slug}/ledger`` name the project; the same
routes under ``/api/ledger`` (``entries``, ``digest``, ``search``) mean "the
calling session's project", so ``beacon-log`` needs only a session id.
"""

import time
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal, get_args

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict
from pydantic import Field as PydanticField
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.api.deps import Db, HumanPrincipal, SettingsDep, get_settings, login_key
from beacon.api.kb import Kb
from beacon.api.params import UrlText
from beacon.auth import cookies
from beacon.auth.principals import (
    OWNER,
    Principal,
    SessionNotOnMachine,
    authenticate_machine,
    bearer_token,
    session_principal,
)
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Forbidden, Invalid, NotFound
from beacon.hookout.contributors import ledger as ledger_hook
from beacon.ledger import append, counts, digest, links, partitions, queries, review
from beacon.ledger.filters import STATUS_BUCKETS, StatusBucket
from beacon.ledger.links import EntryLinks
from beacon.ledger.queries import Entry
from beacon.ledger.schema import DECIDABLE, EntryIn, EntryType
from beacon.models import AgentSession, LedgerCurrent, LedgerQuarantine, Project

router = APIRouter(tags=["ledger"])

MAX_TAIL = 200
TYPE_VALUES: frozenset[str] = frozenset(get_args(EntryType))


# --- who is calling -------------------------------------------------------------


async def ledger_principal(
    request: Request,
    db: Db,
    authorization: Annotated[str | None, Header()] = None,
    x_beacon_session: Annotated[str | None, Header(max_length=200)] = None,
    session_id: Annotated[UrlText | None, Query(max_length=200)] = None,
) -> Principal:
    """H from a valid login cookie, else S from a machine token and a session.

    A FastAPI dependency that *returns a value*: every route that declares
    ``principal: LedgerPrincipal`` gets the typed result, and the route
    never runs when this raises.
    """
    settings = get_settings(request)
    key = login_key(settings)
    cookie = request.cookies.get(cookies.COOKIE_NAME)
    if key is not None and cookie is not None and cookies.is_valid(key, cookie, int(time.time())):
        return OWNER

    token = bearer_token(authorization)
    machine = await authenticate_machine(db, token) if token else None
    if machine is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "log in, or send an enrolled machine's Bearer token with a session id",
        )
    if x_beacon_session and session_id and x_beacon_session != session_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "the X-Beacon-Session header and session_id differ"
        )
    wanted = x_beacon_session or session_id
    if not wanted:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "the ledger needs a session: send X-Beacon-Session or ?session_id=",
        )
    try:
        return await session_principal(db, machine, wanted)
    except SessionNotOnMachine as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc


LedgerPrincipal = Annotated[Principal, Depends(ledger_principal)]


def require_human(principal: Principal) -> None:
    if principal.kind != "human":
        raise Forbidden("only the panel user can do this")


def sees_private(principal: Principal) -> bool:
    """Only the panel user reads ``private`` entries. A session, and so every
    model behind it, reads ``shared`` ones, whatever it asks for."""
    return principal.kind == "human"


async def scoped_project(db: AsyncSession, principal: Principal, slug: str | None) -> Project:
    """The project a request is about, checked against the caller's scope."""
    if slug is None:
        if principal.project_id is None:
            raise Forbidden(
                "this session belongs to no Beacon project (map its repository first)"
                if principal.kind == "session"
                else "name the project: /api/projects/{slug}/ledger/..."
            )
        project = await db.get(Project, principal.project_id)
        if project is None:
            raise NotFound("this session's project no longer exists")
    else:
        project = await projects.get_by_slug(db, slug)
    append.check_scope(principal, project)
    return project


def parse_types(types: str | None) -> tuple[str, ...]:
    if not types:
        return ()
    wanted = tuple(t.strip() for t in types.split(",") if t.strip())
    unknown = set(wanted) - TYPE_VALUES
    if unknown:
        raise Invalid(f"unknown entry type(s): {', '.join(sorted(unknown))}")
    return wanted


def parse_statuses(statuses: str | None, principal: Principal) -> tuple[StatusBucket, ...]:
    """The buckets asked for (the query's pattern already refused unknown
    ones). Only the panel user sees hidden entries, so only it may ask."""
    wanted = set((statuses or "").split(","))
    buckets = tuple(b for b in STATUS_BUCKETS if b in wanted)
    if "hidden" in buckets and principal.kind != "human":
        raise Forbidden("only the panel user sees hidden (retracted or quarantined) entries")
    return buckets


# --- what goes out --------------------------------------------------------------


class GitOut(BaseModel):
    repo: str | None
    branch: str | None
    commit: str | None


class ProvenanceOut(BaseModel):
    """Stamped by Beacon from the credential, never by the client."""

    actor_kind: str
    machine: str | None
    machine_id: str | None
    agent: str | None
    # What the client said; Beacon cannot check it.
    model: str | None
    session: str | None
    trust: str
    time: datetime


class EntryOut(BaseModel):
    specversion: Literal["1.0"] = "1.0"
    id: str
    seq: int
    project: str
    type: EntryType
    subject: str | None
    status: str | None
    summary: str
    body: list[dict[str, Any]]
    supersedes: list[str]
    refs: list[str]
    derived_from: list[str]
    answers: str | None
    covers_until_seq: int | None
    confidence: str | None
    valid_from: datetime | None
    valid_until: datetime | None
    git: GitOut | None
    visibility: str
    source: str
    provenance: ProvenanceOut
    expires_at: datetime | None
    # Panel only: flagged, not hidden. Agents never receive such entries.
    retracted: bool
    quarantined: bool
    # Set while ``quarantined``: the quarantine's reason, when it began, and
    # the actor kind that made it ("human" for the panel user).
    quarantined_reason: str | None
    quarantined_at: datetime | None
    quarantined_by: str | None
    # Later entries that point at this one, among those the reader may see
    # (a session never learns of a private or hidden one this way).
    retracted_by_seq: int | None
    answered_by_seqs: list[int]
    decided_by_seq: int | None


class AppendOut(EntryOut):
    # True: this id was stored before; this is the original entry.
    duplicate: bool


def entry_out(
    entry: Entry,
    slug: str,
    entry_links: EntryLinks,
    quarantine: review.QuarantineNote | None = None,
) -> EntryOut:
    git = (
        GitOut(repo=entry.git_repo, branch=entry.git_branch, commit=entry.git_commit)
        if entry.git_repo or entry.git_branch or entry.git_commit
        else None
    )
    return EntryOut(
        id=entry.id,
        seq=entry.seq,
        project=slug,
        type=entry.type,
        subject=entry.subject,
        status=entry.status,
        summary=entry.summary,
        body=entry.body,
        supersedes=entry.supersedes,
        refs=entry.refs,
        derived_from=entry.derived_from,
        answers=entry.answers,
        covers_until_seq=entry.covers_until_seq,
        confidence=entry.confidence,
        valid_from=entry.valid_from,
        valid_until=entry.valid_until,
        git=git,
        visibility=entry.visibility,
        source=entry.source,
        provenance=ProvenanceOut(
            actor_kind=entry.actor_kind,
            machine=entry.machine,
            machine_id=entry.machine_id,
            agent=entry.agent,
            model=f"client-reported:{entry.model}" if entry.model else None,
            session=entry.session_id,
            trust=entry.trust,
            time=entry.recorded_at,
        ),
        expires_at=entry.expires_at,
        retracted=entry.retracted,
        quarantined=entry.quarantined,
        quarantined_reason=quarantine.reason if quarantine else None,
        quarantined_at=quarantine.at if quarantine else None,
        quarantined_by=quarantine.by if quarantine else None,
        retracted_by_seq=entry_links.retracted_by_seq,
        answered_by_seqs=list(entry_links.answered_by_seqs),
        decided_by_seq=entry_links.decided_by_seq,
    )


async def entries_out(
    db: AsyncSession, principal: Principal, project: Project, entries: Sequence[Entry]
) -> list[EntryOut]:
    """``entries`` with their reverse links, computed under what
    ``principal`` may see, and why the quarantined ones are."""
    found = await links.reverse_links(
        db,
        project.project_id,
        entries,
        include_private=sees_private(principal),
        include_hidden=principal.kind == "human",
    )
    notes = await review.quarantine_notes(
        db, project.project_id, {e.id: e for e in entries if e.quarantined}
    )
    return [
        entry_out(e, project.slug, found.get(e.id, links.NO_LINKS), notes.get(e.id))
        for e in entries
    ]


async def one_out(
    db: AsyncSession, principal: Principal, project: Project, entry: Entry
) -> EntryOut:
    [out] = await entries_out(db, principal, project, [entry])
    return out


class CurrentOut(BaseModel):
    subject: str
    latest_seq: int
    latest_type: str
    kb_ref: str | None
    accepted: EntryOut | None
    pending: EntryOut | None
    latest: EntryOut | None


# --- routes ---------------------------------------------------------------------


async def _append(
    slug: str | None,
    body: EntryIn,
    response: Response,
    db: AsyncSession,
    settings: Settings,
    principal: Principal,
) -> AppendOut:
    project = await scoped_project(db, principal, slug)
    result = await review.record_entry(db, principal, project, body, settings=settings)
    out = await one_out(db, principal, project, result.entry)
    await db.commit()
    response.status_code = status.HTTP_200_OK if result.duplicate else status.HTTP_201_CREATED
    return AppendOut(**out.model_dump(), duplicate=result.duplicate)


APPEND_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"model": AppendOut, "description": "This id was stored before: the original entry"},
    409: {"description": "The project is archived, or the id belongs to another source"},
    422: {"description": "Schema error, or the entry looks like it contains a secret"},
    429: {"description": "Over BEACON_LEDGER_APPEND_PER_MIN for this session"},
}


@router.post(
    "/projects/{slug}/ledger/entries",
    response_model=AppendOut,
    status_code=status.HTTP_201_CREATED,
    responses=APPEND_RESPONSES,
)
async def append_entry(
    slug: UrlText,
    body: EntryIn,
    response: Response,
    db: Db,
    settings: SettingsDep,
    principal: LedgerPrincipal,
) -> AppendOut:
    """Append an entry. Provenance, seq and trust are stamped by the server;
    an agent's decision is always stored as `proposed`."""
    return await _append(slug, body, response, db, settings, principal)


@router.post(
    "/ledger/entries",
    response_model=AppendOut,
    status_code=status.HTTP_201_CREATED,
    responses=APPEND_RESPONSES,
)
async def append_own(
    body: EntryIn, response: Response, db: Db, settings: SettingsDep, principal: LedgerPrincipal
) -> AppendOut:
    """Append to the calling session's own project."""
    return await _append(None, body, response, db, settings, principal)


async def _tail(
    slug: str | None,
    db: AsyncSession,
    principal: Principal,
    *,
    filters: queries.EntryFilter,
    limit: int,
    order: Literal["asc", "desc"],
) -> list[EntryOut]:
    project = await scoped_project(db, principal, slug)
    entries = await queries.entries(
        db,
        project.project_id,
        now=utcnow(),
        filters=filters,
        limit=limit,
        include_private=sees_private(principal),
        include_hidden=principal.kind == "human",
        newest_first=order == "desc",
    )
    return await entries_out(db, principal, project, entries)


TailLimit = Annotated[int, Query(ge=1, le=MAX_TAIL)]
AfterSeq = Annotated[int, Query(ge=0)]
TypesQuery = Annotated[UrlText | None, Query(max_length=200, description="comma-separated types")]
Order = Annotated[Literal["asc", "desc"], Query()]

_BUCKET = "|".join(STATUS_BUCKETS)
StatusQuery = Annotated[
    str | None,
    Query(
        alias="status",
        max_length=200,
        # An unknown bucket fails the pattern: 422, like any bad query value.
        pattern=f"^({_BUCKET})(,({_BUCKET}))*$",
        description=f"comma-separated, any of: {', '.join(STATUS_BUCKETS)}",
    ),
]
MAX_IDS = 100
IdsQuery = Annotated[
    str | None,
    Query(
        max_length=MAX_IDS * 27,
        pattern=rf"^[0-9A-Za-z]{{26}}(,[0-9A-Za-z]{{26}}){{0,{MAX_IDS - 1}}}$",
        description=f"comma-separated entry ids (at most {MAX_IDS}), e.g. link targets",
    ),
]
# Full text over summaries and text parts (the permanent log only), as typed
# into a search box: words, "quoted phrases", -excluded, OR.
TextQuery = Annotated[UrlText | None, Query(min_length=1, max_length=200, description="full text")]


@router.get("/projects/{slug}/ledger/entries", response_model=list[EntryOut])
async def tail(
    slug: UrlText,
    db: Db,
    principal: LedgerPrincipal,
    after_seq: AfterSeq = 0,
    before_seq: Annotated[int | None, Query(ge=1, description="older than this seq")] = None,
    limit: TailLimit = 100,
    types: TypesQuery = None,
    statuses: StatusQuery = None,
    unanswered: Annotated[bool, Query(description="questions nobody answered yet")] = False,
    ids: IdsQuery = None,
    machine_id: Annotated[UrlText | None, Query(max_length=200)] = None,
    session: Annotated[
        UrlText | None, Query(max_length=200, description="filter by session")
    ] = None,
    order: Order = "asc",
    q: TextQuery = None,
) -> list[EntryOut]:
    """Entries between `after_seq` and `before_seq` (both the permanent log
    and live status entries), filtered by type, status bucket, id, machine,
    session and full text (`q`: the permanent log only, so no live status
    entries). `status=hidden` is for the panel user only (403)."""
    filters = queries.EntryFilter(
        after_seq=after_seq,
        before_seq=before_seq,
        types=parse_types(types),
        machine_id=machine_id,
        session_id=session,
        ids=tuple(i.upper() for i in ids.split(",")) if ids else None,
        statuses=parse_statuses(statuses, principal),
        unanswered=unanswered,
        q=q,
    )
    return await _tail(slug, db, principal, filters=filters, limit=limit, order=order)


@router.get("/ledger/entries", response_model=list[EntryOut])
async def tail_own(
    db: Db,
    principal: LedgerPrincipal,
    after_seq: AfterSeq = 0,
    limit: TailLimit = 100,
    types: TypesQuery = None,
    order: Order = "asc",
) -> list[EntryOut]:
    """The tail of the calling session's own project."""
    filters = queries.EntryFilter(after_seq=after_seq, types=parse_types(types))
    return await _tail(None, db, principal, filters=filters, limit=limit, order=order)


@router.get("/projects/{slug}/ledger/entries/{entry_id}", response_model=EntryOut)
async def get_entry(
    slug: UrlText,
    entry_id: Annotated[UrlText, Path(max_length=40)],
    db: Db,
    principal: LedgerPrincipal,
) -> EntryOut:
    """One entry with its full body."""
    project = await scoped_project(db, principal, slug)
    entry = await queries.get_entry(
        db,
        project.project_id,
        entry_id.strip().upper(),
        now=utcnow(),
        include_private=sees_private(principal),
        include_hidden=principal.kind == "human",
    )
    if entry is None:
        raise NotFound(f"no entry {entry_id!r} you can see in {slug!r}")
    return await one_out(db, principal, project, entry)


@router.get("/projects/{slug}/ledger/current", response_model=list[CurrentOut])
async def current(
    slug: UrlText,
    db: Db,
    principal: LedgerPrincipal,
) -> list[CurrentOut]:
    """The compacted view: per subject, the latest, the accepted and the
    pending entry."""
    project = await scoped_project(db, principal, slug)
    items = await queries.current(
        db,
        project.project_id,
        include_private=sees_private(principal),
        include_hidden=principal.kind == "human",
    )
    shown = {e.id: e for i in items for e in (i.accepted, i.pending, i.latest) if e is not None}
    outs = {o.id: o for o in await entries_out(db, principal, project, list(shown.values()))}

    def out(entry: Entry | None) -> EntryOut | None:
        return outs[entry.id] if entry is not None else None

    return [
        CurrentOut(
            subject=i.subject,
            latest_seq=i.latest_seq,
            latest_type=i.latest_type,
            kb_ref=i.kb_ref,
            accepted=out(i.accepted),
            pending=out(i.pending),
            latest=out(i.latest),
        )
        for i in items
    ]


async def search_entries(
    slug: str | None,
    q: str,
    limit: int,
    db: AsyncSession,
    principal: Principal,
) -> list[EntryOut]:
    project = await scoped_project(db, principal, slug)
    entries = await queries.search(
        db,
        project.project_id,
        q,
        limit=limit,
        include_private=sees_private(principal),
        include_hidden=principal.kind == "human",
    )
    return await entries_out(db, principal, project, entries)


async def read_digest(
    slug: str | None,
    db: AsyncSession,
    principal: Principal,
    *,
    budget_chars: int | None,
    advance: bool,
) -> digest.Digest:
    """The digest for ``principal``; the REST routes and the MCP tool both
    call this, so they always return the same text."""
    project = await scoped_project(db, principal, slug)
    readers: list[str] = []
    git_head = None
    if principal.kind == "human":
        # The panel's preview: exactly what every agent gets, without moving
        # anybody's cursor.
        budget = budget_chars or digest.CLI_DEFAULT_BUDGET
    else:
        row = await db.get_one(AgentSession, principal.session_id)
        budget = budget_chars or digest.default_budget(row.tool)
        readers = ledger_hook.consumers(row.session_id, row.machine, row.tool)
        git_head = row.git_head
    now = utcnow()
    result = await digest.build_digest(
        db,
        project,
        budget=budget,
        consumer_ids=readers,
        session_id=principal.session_id,
        git_head=git_head,
        now=now,
    )
    if advance and readers:
        # The caller commits: the REST route below, or the MCP wrapper
        # together with its audit row.
        await digest.advance(db, project.project_id, readers, result.as_of_seq, now)
    return result


async def _digest(
    slug: str | None,
    db: AsyncSession,
    principal: Principal,
    *,
    budget_chars: int | None,
    advance: bool,
) -> PlainTextResponse:
    result = await read_digest(
        slug,
        db,
        principal,
        budget_chars=budget_chars,
        advance=advance,
    )
    await db.commit()
    return PlainTextResponse(result.text, headers={"X-Beacon-Ledger-Seq": str(result.as_of_seq)})


BudgetQuery = Annotated[
    int | None,
    Query(
        ge=digest.MIN_BUDGET,
        le=digest.MAX_BUDGET,
        description="characters; default by tool (codex 8000, else 6000)",
    ),
]
AdvanceQuery = Annotated[bool, Query(description="mark what this digest covers as read")]
DIGEST_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {"text/plain": {}},
        "description": "The digest; X-Beacon-Ledger-Seq names the seq it covers",
    }
}


@router.get(
    "/projects/{slug}/ledger/digest",
    response_class=PlainTextResponse,
    responses=DIGEST_RESPONSES,
)
async def digest_route(
    slug: UrlText,
    db: Db,
    principal: LedgerPrincipal,
    budget_chars: BudgetQuery = None,
    advance: AdvanceQuery = False,
) -> PlainTextResponse:
    """The budgeted, fenced digest an agent reads (plain text)."""
    return await _digest(
        slug,
        db,
        principal,
        budget_chars=budget_chars,
        advance=advance,
    )


@router.get("/ledger/digest", response_class=PlainTextResponse, responses=DIGEST_RESPONSES)
async def digest_own(
    db: Db,
    principal: LedgerPrincipal,
    budget_chars: BudgetQuery = None,
    advance: AdvanceQuery = False,
) -> PlainTextResponse:
    """The digest of the calling session's own project."""
    return await _digest(
        None,
        db,
        principal,
        budget_chars=budget_chars,
        advance=advance,
    )


class TypeCountsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    all: int
    # All but the decided proposals: the list's "any status" view.
    any_status: int
    needs_you: int
    accepted: int
    rejected: int
    hidden: int
    decided: int


class LedgerCountsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: int
    last_recorded_at: datetime | None
    # Every entry type, zeros included.
    by_type: dict[EntryType, TypeCountsOut]


@router.get("/projects/{slug}/ledger/counts", response_model=LedgerCountsOut)
async def ledger_counts(
    slug: UrlText, db: Db, actor: HumanPrincipal, q: TextQuery = None
) -> LedgerCountsOut:
    """Type × status counts over the whole ledger, for the panel's tabs, or
    over what the search `q` finds. Each equals the length of the list
    `?types=<type>&status=<bucket>[&q=<q>]` returns. Panel only: they count
    private and hidden entries."""
    project = await projects.get_by_slug(db, slug)
    result = await counts.panel_counts(db, project.project_id, now=utcnow(), q=q)
    return LedgerCountsOut.model_validate(result)


class DigestEntryOut(BaseModel):
    """One entry line of the digest in its parts, cleaned as the text has
    them (still agent-written text: show it as text)."""

    model_config = ConfigDict(from_attributes=True)

    seq: int
    type: str
    # "accepted by #12" when a verdict came after the entry was written.
    status: str | None
    trust: str
    who: str
    subject: str | None
    summary: str


class DigestSectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: digest.SectionKey
    title: str
    lines: list[str]
    # The same entries as ``lines``, in their parts.
    entries: list[DigestEntryOut]
    shown: int
    # Entries of this section the budget had no room for (for "new": also
    # the ones past the load limit).
    left_out: int


class DigestPreviewOut(BaseModel):
    # Exactly what an agent with no read cursor gets.
    text: str
    # Beacon's header line (project, as-of seq, checkpoint), the text's first;
    # None when not even the frame fits the budget.
    header: str | None
    as_of_seq: int
    budget: int
    chars: int
    # The text's sections, line for line as the text has them; a section
    # none of whose entries fit is not in the text, so not here either.
    sections: list[DigestSectionOut]
    # Entries shown, and entries left out for lack of room.
    shown: int
    omitted: int
    # Of those shown: accepted decisions and conventions, and proposals.
    current: int
    proposed: int
    # Entries no agent's digest has because they are private.
    private_withheld: int


@router.get("/projects/{slug}/ledger/digest/preview", response_model=DigestPreviewOut)
async def digest_preview(
    slug: UrlText,
    db: Db,
    actor: HumanPrincipal,
    budget_chars: Annotated[
        int, Query(ge=digest.MIN_BUDGET, le=digest.MAX_BUDGET, description="characters")
    ] = digest.CLI_DEFAULT_BUDGET,
) -> DigestPreviewOut:
    """The agents' digest in its sections, with what was left out (panel only)."""
    project = await projects.get_by_slug(db, slug)
    preview = await digest.preview_digest(db, project, budget=budget_chars, now=utcnow())
    layout = preview.layout
    text = layout.text
    return DigestPreviewOut(
        text=text,
        header=layout.head[0] if layout.head else None,
        as_of_seq=preview.as_of_seq,
        budget=layout.budget,
        chars=len(text),
        sections=[DigestSectionOut.model_validate(s) for s in layout.sections],
        shown=layout.shown,
        omitted=layout.omitted,
        current=layout.current,
        proposed=layout.proposed,
        private_withheld=preview.private_withheld,
    )


SearchQuery = Annotated[UrlText, Query(min_length=1, max_length=200)]
SearchLimit = Annotated[int, Query(ge=1, le=50)]


@router.get("/projects/{slug}/ledger/search", response_model=list[EntryOut])
async def search(
    slug: UrlText,
    q: SearchQuery,
    db: Db,
    principal: LedgerPrincipal,
    limit: SearchLimit = 20,
) -> list[EntryOut]:
    """Full-text search (summaries and text parts), best match first."""
    return await search_entries(slug, q, limit, db, principal)


@router.get("/ledger/search", response_model=list[EntryOut])
async def search_own(
    q: SearchQuery,
    db: Db,
    principal: LedgerPrincipal,
    limit: SearchLimit = 20,
) -> list[EntryOut]:
    """Search the calling session's own project."""
    return await search_entries(None, q, limit, db, principal)


# --- review queue and quarantine (human decisions) ------------------------------


class Reason(BaseModel):
    reason: str | None = PydanticField(default=None, max_length=review.MAX_REASON)


EntryIdPath = Annotated[UrlText, Path(max_length=40)]


@router.post("/projects/{slug}/ledger/entries/{entry_id}/accept", response_model=EntryOut)
async def accept(
    slug: UrlText, entry_id: EntryIdPath, body: Reason, db: Db, actor: HumanPrincipal
) -> EntryOut:
    """Accept a proposed decision: appends the accepted copy (trust=human)."""
    project = await projects.get_by_slug(db, slug)
    result = await review.accept(db, actor, project, entry_id, body.reason)
    await db.commit()
    return await one_out(db, actor, project, result.entry)


@router.post("/projects/{slug}/ledger/entries/{entry_id}/reject", response_model=EntryOut)
async def reject(
    slug: UrlText, entry_id: EntryIdPath, body: Reason, db: Db, actor: HumanPrincipal
) -> EntryOut:
    """Reject a proposed decision: appends a rejection that supersedes it."""
    project = await projects.get_by_slug(db, slug)
    result = await review.reject(db, actor, project, entry_id, body.reason)
    await db.commit()
    return await one_out(db, actor, project, result.entry)


@router.post("/projects/{slug}/ledger/entries/{entry_id}/retract", response_model=EntryOut)
async def retract(
    slug: UrlText, entry_id: EntryIdPath, body: Reason, db: Db, principal: LedgerPrincipal
) -> EntryOut:
    """Withdraw an entry (the panel user: any; a session: its own
    non-decision entries). Appends a retraction; nothing is deleted."""
    project = await projects.get_by_slug(db, slug)
    result = await review.retract(db, principal, project, entry_id, body.reason)
    await db.commit()
    return await one_out(db, principal, project, result.entry)


class ReviewItemOut(BaseModel):
    project: str
    subject: str
    proposal: EntryOut
    # The decision the proposal would replace, if one is accepted.
    accepted: EntryOut | None
    # Where that decision lives in the knowledge base (its ADR page).
    kb_ref: str | None
    # Accepting would write an ADR page the panel can preview now: the KB
    # link is on, the project has a KB path and the proposal is shared (the
    # preview route refuses exactly the other cases).
    adr_preview_available: bool


@router.get("/ledger/review", response_model=list[ReviewItemOut])
async def review_queue(db: Db, actor: HumanPrincipal, kb: Kb) -> list[ReviewItemOut]:
    """Pending proposals across every project but the archived ones, oldest
    first."""
    items = await queries.review_queue(db)
    found: dict[str, EntryLinks] = {}
    notes: dict[str, review.QuarantineNote] = {}
    for project_id in {item.project_id for item in items}:
        mine = [e for i in items if i.project_id == project_id for e in (i.proposal, i.accepted)]
        shown = [e for e in mine if e is not None]
        found |= await links.reverse_links(
            db, project_id, shown, include_private=True, include_hidden=True
        )
        notes |= await review.quarantine_notes(
            db, project_id, {e.id: e for e in shown if e.quarantined}
        )

    def out(entry: Entry, slug: str) -> EntryOut:
        return entry_out(entry, slug, found.get(entry.id, links.NO_LINKS), notes.get(entry.id))

    def previewable(item: queries.ReviewItem) -> bool:
        proposal = item.proposal
        return (
            kb is not None
            and item.kb_path is not None
            and proposal.type in DECIDABLE
            and proposal.visibility != "private"
        )

    return [
        ReviewItemOut(
            project=item.slug,
            subject=item.subject,
            proposal=out(item.proposal, item.slug),
            accepted=out(item.accepted, item.slug) if item.accepted else None,
            kb_ref=item.kb_ref,
            adr_preview_available=previewable(item),
        )
        for item in items
    ]


class LedgerHealth(BaseModel):
    # Proposals waiting for a decision (the panel's badge); not in archived
    # projects, like the review queue.
    pending_reviews: int
    # Status rows that landed in ephemeral_default: the ledger.partitions job
    # has not run for a while. Should be 0.
    default_partition_rows: int


@router.get("/ledger/health", response_model=LedgerHealth)
async def ledger_health(db: Db, actor: HumanPrincipal) -> LedgerHealth:
    pending = await db.scalar(
        select(func.count())
        .select_from(LedgerCurrent)
        .join(Project, Project.project_id == LedgerCurrent.project_id)
        .where(LedgerCurrent.pending_seq.is_not(None), Project.archived_at.is_(None))
    )
    return LedgerHealth(
        pending_reviews=int(pending or 0),
        default_partition_rows=await partitions.default_partition_rows(db),
    )


class QuarantineIn(BaseModel):
    # None: every project.
    project: str | None = PydanticField(default=None, max_length=200)
    source_kind: Literal["machine", "session"]
    source_id: str = PydanticField(min_length=1, max_length=200)
    reason: str = PydanticField(default="", max_length=review.MAX_REASON)


class QuarantineOut(BaseModel):
    quarantine_id: str
    project: str | None
    source_kind: str
    source_id: str
    reason: str
    created_at: datetime
    lifted_at: datetime | None


async def _quarantine_out(db: AsyncSession, row: LedgerQuarantine) -> QuarantineOut:
    slug = None
    if row.project_id is not None:
        slug = await db.scalar(select(Project.slug).where(Project.project_id == row.project_id))
    return QuarantineOut(
        quarantine_id=row.quarantine_id,
        project=slug,
        source_kind=row.source_kind,
        source_id=row.source_id,
        reason=row.reason,
        created_at=row.created_at,
        lifted_at=row.lifted_at,
    )


@router.get("/ledger/quarantine", response_model=list[QuarantineOut])
async def list_quarantines(
    db: Db, actor: HumanPrincipal, include_lifted: bool = False
) -> list[QuarantineOut]:
    query = select(LedgerQuarantine).order_by(LedgerQuarantine.created_at.desc())
    if not include_lifted:
        query = query.where(LedgerQuarantine.lifted_at.is_(None))
    return [await _quarantine_out(db, row) for row in await db.scalars(query)]


@router.post(
    "/ledger/quarantine", response_model=QuarantineOut, status_code=status.HTTP_201_CREATED
)
async def quarantine(body: QuarantineIn, db: Db, actor: HumanPrincipal) -> QuarantineOut:
    """Hide a machine's or a session's entries from every agent, at once."""
    project = await projects.get_by_slug(db, body.project) if body.project else None
    row = await review.quarantine(
        db,
        actor,
        project=project,
        source_kind=body.source_kind,
        source_id=body.source_id,
        reason=body.reason,
    )
    await db.commit()
    return await _quarantine_out(db, row)


@router.delete("/ledger/quarantine/{quarantine_id}", response_model=QuarantineOut)
async def lift_quarantine(
    quarantine_id: Annotated[UrlText, Path(max_length=40)], db: Db, actor: HumanPrincipal
) -> QuarantineOut:
    """Lift a quarantine: the entries show again (nothing was deleted)."""
    row = await review.lift(db, actor, quarantine_id)
    await db.commit()
    return await _quarantine_out(db, row)
