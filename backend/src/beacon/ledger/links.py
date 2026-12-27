"""Reverse links: which later entries point at an entry.

An entry names what it supersedes and what it answers; the other direction
("retracted by #115", "answered by #110", "accepted by #104") is found
here, for one page of entries at a time.

The links are computed under the reader's own visibility: only entries the
reader may load point anywhere. A session therefore never learns from a
link that a private answer, or a hidden verdict, exists (not even its seq).
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ledger.queries import Entry, entries_sql, hidden_filter, visibilities

VERDICT_STATUSES = frozenset(["accepted", "rejected"])


@dataclass(frozen=True, slots=True)
class EntryLinks:
    # The retraction that withdrew this entry.
    retracted_by_seq: int | None = None
    # The answers to this question, oldest first.
    answered_by_seqs: tuple[int, ...] = ()
    # The human's verdict (accepted / rejected) on this proposal.
    decided_by_seq: int | None = None


NO_LINKS = EntryLinks()


async def reverse_links(
    db: AsyncSession,
    project_id: str,
    entries: Sequence[Entry],
    *,
    include_private: bool,
    include_hidden: bool,
) -> dict[str, EntryLinks]:
    """The links pointing at each of ``entries``, by entry id (an entry
    nothing points at has no key)."""
    by_id = {e.id: e for e in entries}
    if not by_id:
        return {}
    # Only permanent entries point at others: retractions, verdicts, answers.
    where = "(e.supersedes && CAST(:ids AS text[]) OR e.answers = ANY(:ids))"
    sql = (
        "SELECT t.seq, t.type, t.status, t.trust, t.supersedes, t.answers "
        f"FROM ({entries_sql(where, ephemeral=False)}) t "
        f"WHERE {hidden_filter(include_hidden)} ORDER BY t.seq"
    )
    params = {
        "pid": project_id,
        "vis": visibilities(include_private=include_private),
        "ids": list(by_id),
    }
    retracted_by: dict[str, int] = {}
    decided_by: dict[str, int] = {}
    answered_by: defaultdict[str, list[int]] = defaultdict(list)
    # nosemgrep: avoid-sqlalchemy-text -- fixed SQL, values bound
    for row in (await db.execute(text(sql), params)).mappings():
        if row["answers"] in by_id:
            answered_by[row["answers"]].append(row["seq"])
        for target in row["supersedes"]:
            if target not in by_id:
                continue
            if row["type"] == "retraction":
                # Retracting twice keeps the first (as ``ledger_retracted`` does).
                retracted_by.setdefault(target, row["seq"])
            elif _is_verdict(row["trust"], row["status"], by_id[target]):
                # Only one verdict is possible; the newest would win anyway,
                # as in ``queries.verdicts``.
                decided_by[target] = row["seq"]
    return {
        entry_id: EntryLinks(
            retracted_by_seq=retracted_by.get(entry_id),
            answered_by_seqs=tuple(answered_by.get(entry_id, ())),
            decided_by_seq=decided_by.get(entry_id),
        )
        for entry_id in retracted_by.keys() | decided_by.keys() | answered_by.keys()
    }


def _is_verdict(trust: str, status: str | None, target: Entry) -> bool:
    """A human's accepted / rejected entry superseding a proposal is its
    verdict (an accepted decision superseding an older accepted one is not)."""
    return target.status == "proposed" and trust == "human" and status in VERDICT_STATUSES
