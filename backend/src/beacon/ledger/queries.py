"""Reading the ledger: tail, one entry, the compacted view, search, the
review queue.

Every read says whether ``private`` entries may come back
(``include_private``):

* ``True``: the panel (the human) and Beacon's own bookkeeping (an append's
  duplicate check, a review), which see everything;
* ``False``: every other reader (a session and its machine, MCP, the hook
  digest, Beacon's chat and its embedder, checkpoints, the knowledge-base
  export), which reads ``shared`` entries only. Filtered here, in the query,
  so a private entry is never even loaded for a model or a KB page.

Agent-facing reads (``include_hidden=False``) also leave out entries that
were retracted or whose source is quarantined. The panel passes
``include_hidden=True`` and gets them with ``retracted`` / ``quarantined``
flags, so it can show them with a badge.

The queries are SQL text: the tail is a ``UNION ALL`` of the permanent and
the ephemeral table (one counter feeds both, so one ``seq`` order covers
them), which reads more plainly as SQL than as a SQLAlchemy expression.
Every value is a bind parameter; only fixed fragments are joined. Each
query compares ``project_id`` to a parameter, which lets Postgres skip
every other project's partition.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ledger.filters import UNANSWERED, StatusBucket, any_bucket_sql
from beacon.models import LedgerCurrent, Project

ENTRY_COLUMNS = (
    "project_id",
    "seq",
    "id",
    "type",
    "subject",
    "status",
    "summary",
    "body",
    "refs",
    "supersedes",
    "answers",
    "derived_from",
    "covers_until_seq",
    "confidence",
    "valid_from",
    "valid_until",
    "git_repo",
    "git_branch",
    "git_commit",
    "visibility",
    "trust",
    "source",
    "actor_kind",
    "machine_id",
    "machine",
    "session_id",
    "agent",
    "model",
    "recorded_at",
)

# What a non-human reader may load: agents, models, embeddings, checkpoints
# and the KB export.
AGENT_VISIBILITIES = ("shared",)
# What the panel may load.
ALL_VISIBILITIES = ("shared", "private")


def visibilities(*, include_private: bool) -> list[str]:
    return list(ALL_VISIBILITIES if include_private else AGENT_VISIBILITIES)


@dataclass(frozen=True)
class Entry:
    """One stored entry, as every reader sees it (a plain value, detached
    from the database session)."""

    project_id: str
    seq: int
    id: str
    type: str
    subject: str | None
    status: str | None
    summary: str
    body: list[dict[str, Any]]
    refs: list[str]
    supersedes: list[str]
    answers: str | None
    derived_from: list[str]
    covers_until_seq: int | None
    confidence: str | None
    valid_from: datetime | None
    valid_until: datetime | None
    git_repo: str | None
    git_branch: str | None
    git_commit: str | None
    visibility: str
    trust: str
    source: str
    actor_kind: str
    machine_id: str | None
    machine: str | None
    session_id: str | None
    agent: str | None
    model: str | None
    recorded_at: datetime
    # Set for `status` entries (the ephemeral table) only.
    expires_at: datetime | None = None
    retracted: bool = False
    quarantined: bool = False

    @classmethod
    def from_row(cls, row: Mapping[Any, Any]) -> "Entry":
        values = {name: row[name] for name in ENTRY_COLUMNS}
        return cls(
            **values,
            expires_at=row.get("expires_at"),
            retracted=bool(row.get("retracted", False)),
            quarantined=bool(row.get("quarantined", False)),
        )


_COLS = ", ".join(f"e.{c}" for c in ENTRY_COLUMNS)

# Flags computed per row. The quarantine matches the entry's machine or
# session, for this project or for every project (project_id NULL).
_FLAGS = """
    EXISTS (SELECT 1 FROM ledger_retracted r
             WHERE r.project_id = e.project_id AND r.entry_id = e.id) AS retracted,
    EXISTS (SELECT 1 FROM ledger_quarantine q
             WHERE q.lifted_at IS NULL
               AND (q.project_id IS NULL OR q.project_id = e.project_id)
               AND ((q.source_kind = 'machine' AND q.source_id = e.machine_id)
                 OR (q.source_kind = 'session' AND q.source_id = e.session_id))) AS quarantined
"""


def entries_sql(where: str, *, ephemeral: bool = True) -> str:
    """Both tables, with flags, filtered by ``where`` (a fixed fragment that
    refers to ``e.`` columns and bind parameters)."""
    permanent = (
        f"SELECT {_COLS}, NULL::timestamptz AS expires_at, {_FLAGS} "
        f"FROM ledger e WHERE e.project_id = :pid AND e.visibility = ANY(:vis) AND {where}"
    )
    if not ephemeral:
        return permanent
    short_lived = (
        f"SELECT {_COLS}, e.expires_at, {_FLAGS} "
        f"FROM ephemeral e WHERE e.project_id = :pid AND e.visibility = ANY(:vis) "
        f"AND e.expires_at > :now AND {where}"
    )
    return f"{permanent} UNION ALL {short_lived}"


def hidden_filter(include_hidden: bool) -> str:
    return "TRUE" if include_hidden else "NOT t.retracted AND NOT t.quarantined"


async def _fetch(db: AsyncSession, sql: str, params: dict[str, Any]) -> list[Entry]:
    rows = (await db.execute(text(sql), params)).mappings().all()
    return [Entry.from_row(row) for row in rows]


@dataclass(frozen=True, slots=True)
class EntryFilter:
    """What a list asks for, on top of what the reader may see. Every field
    narrows the list; the defaults narrow nothing."""

    after_seq: int = 0
    before_seq: int | None = None
    types: tuple[str, ...] = ()
    machine_id: str | None = None
    session_id: str | None = None
    # Entry ids (upper case); None: any. An empty tuple matches nothing.
    ids: tuple[str, ...] | None = None
    # Entries in any of these status buckets (``filters.py``); empty: any.
    statuses: tuple[StatusBucket, ...] = ()
    # Questions nobody answered yet (in a way the reader can see).
    unanswered: bool = False
    # Full text (``websearch_to_tsquery`` syntax) over summaries and text
    # parts; None: any. Live status entries have no search text, so a search
    # reads the permanent log only.
    q: str | None = None


# The permanent log's full-text condition, with ``:q`` the query as typed.
MATCHES = "e.search @@ websearch_to_tsquery('simple', :q)"


async def entries(
    db: AsyncSession,
    project_id: str,
    *,
    now: datetime,
    filters: EntryFilter,
    limit: int,
    include_private: bool,
    include_hidden: bool,
    newest_first: bool = False,
) -> list[Entry]:
    """The entries ``filters`` picks, oldest first (or the newest ``limit``
    of them, newest first)."""
    # ``where`` filters each table's rows, ``outer`` the rows with their flags.
    where = ["e.seq > :after"]
    outer = [hidden_filter(include_hidden)]
    params: dict[str, Any] = {
        "pid": project_id,
        "vis": visibilities(include_private=include_private),
        "now": now,
        "after": filters.after_seq,
        "limit": limit,
    }
    if filters.before_seq is not None:
        where.append("e.seq < :before")
        params["before"] = filters.before_seq
    if filters.types:
        where.append("e.type = ANY(:types)")
        params["types"] = list(filters.types)
    if filters.machine_id is not None:
        where.append("e.machine_id = :machine_id")
        params["machine_id"] = filters.machine_id
    if filters.session_id is not None:
        where.append("e.session_id = :session_id")
        params["session_id"] = filters.session_id
    if filters.ids is not None:
        where.append("e.id = ANY(:ids)")
        params["ids"] = list(filters.ids)
    if filters.statuses:
        outer.append(any_bucket_sql(filters.statuses, include_hidden=include_hidden))
    if filters.unanswered:
        outer.append(UNANSWERED)
    if filters.q is not None:
        where.append(MATCHES)
        params["q"] = filters.q
    order = "DESC" if newest_first else "ASC"
    rows = entries_sql(" AND ".join(where), ephemeral=filters.q is None)
    sql = (
        f"SELECT * FROM ({rows}) t WHERE {' AND '.join(outer)} ORDER BY t.seq {order} LIMIT :limit"
    )
    return await _fetch(db, sql, params)


async def tail(
    db: AsyncSession,
    project_id: str,
    *,
    now: datetime,
    after_seq: int = 0,
    limit: int = 200,
    types: Sequence[str] | None = None,
    include_private: bool,
    include_hidden: bool = False,
    newest_first: bool = False,
) -> list[Entry]:
    """Entries after ``after_seq``, oldest first (or the newest ``limit``
    of them, newest first)."""
    return await entries(
        db,
        project_id,
        now=now,
        filters=EntryFilter(after_seq=after_seq, types=tuple(types or ())),
        limit=limit,
        include_private=include_private,
        include_hidden=include_hidden,
        newest_first=newest_first,
    )


async def recorded_between(
    db: AsyncSession,
    project_id: str,
    *,
    start: datetime,
    end: datetime,
    types: Sequence[str],
    include_private: bool,
    limit: int = 2_000,
) -> list[Entry]:
    """Permanent entries of ``types`` recorded in ``[start, end)``, oldest
    first, without retracted or quarantined ones (the KB's daily log)."""
    where = "e.type = ANY(:types) AND e.recorded_at >= :start AND e.recorded_at < :end"
    sql = (
        f"SELECT * FROM ({entries_sql(where, ephemeral=False)}) t "
        f"WHERE {hidden_filter(False)} ORDER BY t.seq LIMIT :limit"
    )
    params = {
        "pid": project_id,
        "vis": visibilities(include_private=include_private),
        "types": list(types),
        "start": start,
        "end": end,
        "limit": limit,
    }
    return await _fetch(db, sql, params)


async def verdicts(
    db: AsyncSession,
    project_id: str,
    proposal_ids: Sequence[str],
    *,
    include_private: bool,
    up_to_seq: int,
    include_hidden: bool = False,
) -> dict[str, Entry]:
    """For each proposal id, the human's verdict on it (the ``accepted`` or
    ``rejected`` entry that supersedes it) recorded up to ``up_to_seq``.
    A proposal still waiting has no key. Only one verdict per proposal is
    possible (review refuses a second), but the newest wins anyway.

    ``include_hidden``: a retracted or quarantined verdict is hidden from
    readers but still *is* the proposal's verdict, which is what "has this been
    decided?" must ask."""
    if not proposal_ids:
        return {}
    where = (
        "e.supersedes && CAST(:ids AS text[]) AND e.status IN ('accepted', 'rejected') "
        "AND e.trust = 'human' AND e.seq <= :upto"
    )
    sql = (
        f"SELECT * FROM ({entries_sql(where, ephemeral=False)}) t "
        f"WHERE {hidden_filter(include_hidden)} ORDER BY t.seq"
    )
    params = {
        "pid": project_id,
        "vis": visibilities(include_private=include_private),
        "ids": list(proposal_ids),
        "upto": up_to_seq,
    }
    found: dict[str, Entry] = {}
    for verdict in await _fetch(db, sql, params):
        for target in verdict.supersedes:
            if target in proposal_ids:
                found[target] = verdict
    return found


async def count_after(
    db: AsyncSession,
    project_id: str,
    *,
    now: datetime,
    after_seq: int,
    include_private: bool,
) -> int:
    """How many visible entries there are after ``after_seq`` (for the
    digest's "K older entries omitted")."""
    sql = f"SELECT count(*) FROM ({entries_sql('e.seq > :after')}) t WHERE {hidden_filter(False)}"
    params = {
        "pid": project_id,
        "vis": visibilities(include_private=include_private),
        "now": now,
        "after": after_seq,
    }
    return int((await db.execute(text(sql), params)).scalar_one())


async def get_entry(
    db: AsyncSession,
    project_id: str,
    entry_id: str,
    *,
    now: datetime,
    include_private: bool,
    include_hidden: bool = True,
) -> Entry | None:
    sql = (
        f"SELECT * FROM ({entries_sql('e.id = :id')}) t "
        f"WHERE {hidden_filter(include_hidden)} LIMIT 1"
    )
    entries = await _fetch(
        db,
        sql,
        {
            "pid": project_id,
            "vis": visibilities(include_private=include_private),
            "now": now,
            "id": entry_id,
        },
    )
    return entries[0] if entries else None


async def entries_by_seq(
    db: AsyncSession, project_id: str, seqs: Sequence[int], *, include_private: bool
) -> dict[int, Entry]:
    if not seqs:
        return {}
    sql = f"SELECT * FROM ({entries_sql('e.seq = ANY(:seqs)', ephemeral=False)}) t"
    entries = await _fetch(
        db,
        sql,
        {
            "pid": project_id,
            "vis": visibilities(include_private=include_private),
            "seqs": list(seqs),
        },
    )
    return {e.seq: e for e in entries}


@dataclass(frozen=True)
class CurrentItem:
    """One subject of the compacted view."""

    subject: str
    latest_seq: int
    latest_type: str
    kb_ref: str | None
    accepted: Entry | None
    pending: Entry | None
    latest: Entry | None


async def current(
    db: AsyncSession,
    project_id: str,
    *,
    include_private: bool,
    include_hidden: bool = False,
    subjects_with: str | None = None,
) -> list[CurrentItem]:
    """The compacted view, subject by subject. An entry the reader may not
    see (visibility, retraction, quarantine) is None in its slot."""
    where = ""
    if subjects_with == "accepted":
        where = "AND accepted_seq IS NOT NULL"
    elif subjects_with == "pending":
        where = "AND pending_seq IS NOT NULL"
    rows = (
        await db.execute(
            text(
                "SELECT subject, latest_seq, latest_type, accepted_seq, pending_seq, kb_ref "
                f"FROM ledger_current WHERE project_id = :pid {where} ORDER BY subject"
            ),
            {"pid": project_id},
        )
    ).all()
    wanted = {s for r in rows for s in (r.accepted_seq, r.pending_seq, r.latest_seq) if s}
    found = await entries_by_seq(db, project_id, sorted(wanted), include_private=include_private)

    def visible(seq: int | None) -> Entry | None:
        entry = found.get(seq) if seq is not None else None
        if entry is None or (not include_hidden and (entry.retracted or entry.quarantined)):
            return None
        return entry

    items = []
    for r in rows:
        # A subject none of whose entries this reader may read does not
        # exist for it: its name, counters and KB page would give it away.
        if not any(seq in found for seq in (r.accepted_seq, r.pending_seq, r.latest_seq)):
            continue
        items.append(
            CurrentItem(
                subject=r.subject,
                latest_seq=r.latest_seq,
                latest_type=r.latest_type,
                # The page was made from the accepted entry: hidden with it. A
                # retired decision has no accepted entry; its latest entry (the
                # retirement, which inherits the visibility) decides instead.
                kb_ref=r.kb_ref if (r.accepted_seq or r.latest_seq) in found else None,
                accepted=visible(r.accepted_seq),
                pending=visible(r.pending_seq),
                latest=visible(r.latest_seq),
            )
        )
    return items


async def open_questions(
    db: AsyncSession, project_id: str, *, include_private: bool, limit: int = 100
) -> list[Entry]:
    """Questions nobody answered (no visible answer refers to them)."""
    sql = (
        f"SELECT * FROM ({entries_sql("e.type = 'question'", ephemeral=False)}) t "
        f"WHERE {UNANSWERED} ORDER BY t.seq DESC LIMIT :limit"
    )
    return await _fetch(
        db,
        sql,
        {"pid": project_id, "vis": visibilities(include_private=include_private), "limit": limit},
    )


async def latest_checkpoint(
    db: AsyncSession, project_id: str, *, include_private: bool
) -> Entry | None:
    sql = (
        f"SELECT * FROM ({entries_sql("e.type = 'checkpoint'", ephemeral=False)}) t "
        f"WHERE {hidden_filter(False)} ORDER BY t.seq DESC LIMIT 1"
    )
    entries = await _fetch(
        db, sql, {"pid": project_id, "vis": visibilities(include_private=include_private)}
    )
    return entries[0] if entries else None


async def search(
    db: AsyncSession,
    project_id: str,
    q: str,
    *,
    limit: int = 20,
    include_private: bool,
    include_hidden: bool = False,
) -> list[Entry]:
    """Full-text search over summaries and text parts, best match first.

    ``websearch_to_tsquery`` takes what people type into a search box
    (words, "quoted phrases", -excluded) and never fails on odd input,
    unlike ``to_tsquery``.
    """
    sql = (
        f"SELECT t.* FROM ({entries_sql('TRUE', ephemeral=False)}) t "
        "JOIN ledger s ON s.project_id = t.project_id AND s.seq = t.seq "
        f"WHERE {hidden_filter(include_hidden)} "
        "AND s.search @@ websearch_to_tsquery('simple', :q) "
        "ORDER BY ts_rank(s.search, websearch_to_tsquery('simple', :q)) DESC, t.seq DESC "
        "LIMIT :limit"
    )
    return await _fetch(
        db,
        sql,
        {
            "pid": project_id,
            "vis": visibilities(include_private=include_private),
            "q": q,
            "limit": limit,
        },
    )


async def as_of(db: AsyncSession, project_id: str) -> int:
    """The newest ``seq`` the project has (0 when empty)."""
    value = await db.scalar(
        text("SELECT next_seq - 1 FROM ledger_counters WHERE project_id = :pid"),
        {"pid": project_id},
    )
    return int(value or 0)


@dataclass(frozen=True)
class ReviewItem:
    project_id: str
    slug: str
    subject: str
    proposal: Entry
    # The decision the proposal would replace, if one is accepted.
    accepted: Entry | None
    # Where that decision lives in the knowledge base (its ADR page).
    kb_ref: str | None
    # The project's KB space (None: not linked), where an accepted ADR goes.
    kb_path: str | None


def pending_live() -> ColumnElement[bool]:
    """A subject whose proposal waits for a verdict, in a project that can still give one.

    The one spelling of the review queue's rule, which the panel's badge and
    the per-project counts share: an archived project's ledger is read-only,
    so its proposals wait for nobody. Needs ``ledger_current`` joined to
    ``projects``.
    """
    return and_(LedgerCurrent.pending_seq.is_not(None), Project.archived_at.is_(None))


async def pending_review_count(db: AsyncSession) -> int:
    """How many proposals the review queue holds, across every project."""
    count = await db.scalar(
        select(func.count())
        .select_from(LedgerCurrent)
        .join(Project, Project.project_id == LedgerCurrent.project_id)
        .where(pending_live())
    )
    return int(count or 0)


async def review_queue(db: AsyncSession) -> list[ReviewItem]:
    """Pending proposals across every project, oldest first (see ``pending_live``)."""
    rows = (
        await db.execute(
            select(LedgerCurrent.project_id, Project.slug, Project.kb_path)
            .join(Project, Project.project_id == LedgerCurrent.project_id)
            .where(pending_live())
            .group_by(LedgerCurrent.project_id, Project.slug, Project.kb_path)
            .order_by(Project.slug)
        )
    ).all()
    items: list[ReviewItem] = []
    for project_id, slug, kb_path in rows:
        for item in await current(
            db, project_id, include_private=True, include_hidden=True, subjects_with="pending"
        ):
            if item.pending is not None:
                items.append(
                    ReviewItem(
                        project_id=project_id,
                        slug=slug,
                        subject=item.subject,
                        proposal=item.pending,
                        accepted=item.accepted,
                        kb_ref=item.kb_ref,
                        kb_path=kb_path,
                    )
                )
    items.sort(key=lambda i: i.proposal.recorded_at)
    return items


async def accepted_without_kb_ref(db: AsyncSession, project_id: str) -> list[CurrentItem]:
    """Accepted decisions not yet written to the knowledge base (for the KB
    link, PLAN-007). The KB reads what agents read, never a ``private`` entry;
    the second check is defence in depth for the one place an ADR is made."""
    items = await current(db, project_id, include_private=False, subjects_with="accepted")
    return [
        i
        for i in items
        if i.kb_ref is None and i.accepted is not None and i.accepted.visibility != "private"
    ]
