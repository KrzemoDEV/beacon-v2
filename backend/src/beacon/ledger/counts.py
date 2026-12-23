"""How many entries a project's ledger has, by type and status bucket.

For the panel only: the counts include ``private`` entries and hidden ones
(retracted, quarantined), which no session or model may learn exist. The
status buckets are the same SQL as the entry list's ``status`` filter
(``filters.py``), so each count equals the length of the list it labels.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import get_args

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ledger.filters import STATUS_BUCKETS, bucket_sql
from beacon.ledger.queries import ALL_VISIBILITIES, MATCHES, entries_sql, hidden_filter
from beacon.ledger.schema import EntryType

ENTRY_TYPES: tuple[str, ...] = get_args(EntryType)


@dataclass(frozen=True, slots=True)
class TypeCounts:
    all: int = 0
    # Everything but the decided proposals (the list's default view).
    any_status: int = 0
    needs_you: int = 0
    accepted: int = 0
    rejected: int = 0
    hidden: int = 0
    decided: int = 0


@dataclass(frozen=True, slots=True)
class LedgerCounts:
    total: int
    last_recorded_at: datetime | None
    # Every entry type, with zeros for the ones the ledger has none of.
    by_type: dict[str, TypeCounts]


def _counts_sql(*, search: bool) -> str:
    # One ``count(*) FILTER (WHERE …)`` column per bucket, in one pass over
    # both tables. The panel sees hidden entries, hence include_hidden=True.
    # A search reads the permanent log only, as the list's search does.
    columns = ", ".join(
        f"count(*) FILTER (WHERE {bucket_sql(b, include_hidden=True)}) AS {b}"
        for b in STATUS_BUCKETS
    )
    rows = entries_sql(MATCHES, ephemeral=False) if search else entries_sql("TRUE")
    return (
        f"SELECT t.type, count(*) AS total, max(t.recorded_at) AS last_recorded_at, {columns} "
        f"FROM ({rows}) t GROUP BY t.type"
    )


async def panel_counts(
    db: AsyncSession, project_id: str, *, now: datetime, q: str | None = None
) -> LedgerCounts:
    """Type × status counts over the whole ledger (live status entries
    included, as the list shows them), or over the entries the full-text
    search ``q`` finds. Panel only: see the module docstring."""
    params = {"pid": project_id, "vis": list(ALL_VISIBILITIES), "now": now, "q": q}
    rows = (await db.execute(text(_counts_sql(search=q is not None)), params)).mappings()
    by_type = dict.fromkeys(ENTRY_TYPES, TypeCounts())
    last: datetime | None = None
    for row in rows:
        buckets = {b: int(row[b]) for b in STATUS_BUCKETS}
        by_type[row["type"]] = TypeCounts(
            all=int(row["total"]), any_status=int(row["total"]) - buckets["decided"], **buckets
        )
        last = row["last_recorded_at"] if last is None else max(last, row["last_recorded_at"])
    return LedgerCounts(
        total=sum(c.all for c in by_type.values()), last_recorded_at=last, by_type=by_type
    )


async def private_count(db: AsyncSession, project_id: str, *, now: datetime) -> int:
    """How many ``private`` entries the project has that are not hidden: what
    the panel sees and every agent's digest leaves out."""
    sql = f"SELECT count(*) FROM ({entries_sql('TRUE')}) t WHERE {hidden_filter(False)}"
    params = {"pid": project_id, "vis": ["private"], "now": now}
    # nosemgrep: avoid-sqlalchemy-text -- fixed SQL, values bound
    return int((await db.execute(text(sql), params)).scalar_one())
