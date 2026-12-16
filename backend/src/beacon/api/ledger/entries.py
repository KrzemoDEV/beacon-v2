"""Append, read, search and digest a project's ledger (both principals)."""

from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Path, Query, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.deps import Db, SettingsDep
from beacon.api.ledger.principal import LedgerPrincipal
from beacon.api.params import UrlText
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Forbidden, Invalid, NotFound
from beacon.ledger import digest, queries, review
from beacon.ledger.filters import STATUS_BUCKETS, StatusBucket
from beacon.ledger.queries import Entry
from beacon.ledger.schema import EntryIn, EntryType
from beacon.ledger.views import (
    AppendOut,
    EntryOut,
    ReadScope,
    entries_out,
    one_out,
    read_digest,
    scoped_project,
    search_entries,
)

router = APIRouter(tags=["ledger"])

MAX_TAIL = 200
TYPE_VALUES: frozenset[str] = frozenset(get_args(EntryType))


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
    if "hidden" in buckets and not ReadScope.of(principal).include_hidden:
        raise Forbidden("only the panel user sees hidden (retracted or quarantined) entries")
    return buckets


class CurrentOut(BaseModel):
    subject: str
    latest_seq: int
    latest_type: str
    kb_ref: str | None
    accepted: EntryOut | None
    pending: EntryOut | None
    latest: EntryOut | None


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
    scope = ReadScope.of(principal)
    entries = await queries.entries(
        db,
        project.project_id,
        now=utcnow(),
        filters=filters,
        limit=limit,
        include_private=scope.include_private,
        include_hidden=scope.include_hidden,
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
    scope = ReadScope.of(principal)
    entry = await queries.get_entry(
        db,
        project.project_id,
        entry_id.strip().upper(),
        now=utcnow(),
        include_private=scope.include_private,
        include_hidden=scope.include_hidden,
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
    scope = ReadScope.of(principal)
    items = await queries.current(
        db,
        project.project_id,
        include_private=scope.include_private,
        include_hidden=scope.include_hidden,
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
