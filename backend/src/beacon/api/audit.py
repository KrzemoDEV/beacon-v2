"""GET /api/audit: the audit log, newest first, for the panel.

Both routes take the same filters, each repeatable and each a word of the
stored vocabulary (``models.ActorKind`` / ``models.AuditOutcome``):
``?outcome=denied&outcome=refused&actor_kind=human``. Values of one filter
are OR-ed, the two filters are AND-ed.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import InstrumentedAttribute

from beacon.api.deps import CurrentUser, Db
from beacon.models import ACTOR_KINDS, AUDIT_OUTCOMES, ActorKind, AuditEntry, AuditOutcome

router = APIRouter(tags=["audit"], dependencies=[CurrentUser])

# None (the parameter left out) means "any"; FastAPI reads a list[...] query
# parameter from the repeated key and refuses a word outside the Literal.
OutcomeFilter = Annotated[list[AuditOutcome] | None, Query()]
ActorKindFilter = Annotated[list[ActorKind] | None, Query()]


class AuditRow(BaseModel):
    id: int
    at: datetime
    actor_kind: str
    actor_id: str
    action: str
    target: str | None
    payload_digest: str | None
    outcome: str
    # A short line in Beacon's words ("wrong password"); None on rows
    # written before details existed (the panel shows the digest then).
    detail: str | None


class AuditCounts(BaseModel):
    """Facet counts: each set is counted under the *other* filter only, so
    the panel's outcome tabs show what picking a tab would give under the
    chosen actors, and the reverse. Every stored word is a key (0 if none)."""

    # Rows matching both filters (what the list pages through).
    total: int
    # Per outcome, under the actor filter only.
    by_outcome: dict[AuditOutcome, int]
    # Per actor kind, under the outcome filter only.
    by_actor_kind: dict[ActorKind, int]


def _where(
    outcome: list[AuditOutcome] | None, actor_kind: list[ActorKind] | None
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if outcome:
        conditions.append(AuditEntry.outcome.in_(outcome))
    if actor_kind:
        conditions.append(AuditEntry.actor_kind.in_(actor_kind))
    return conditions


@router.get("/audit", response_model=list[AuditRow])
async def list_audit(
    db: Db,
    outcome: OutcomeFilter = None,
    actor_kind: ActorKindFilter = None,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AuditRow]:
    """One page of the log. Pass the smallest ``id`` you have as ``before_id``
    for the next (older) page; ids only grow, so pages never overlap."""
    query = (
        select(AuditEntry)
        .where(*_where(outcome, actor_kind))
        .order_by(AuditEntry.id.desc())
        .limit(limit)
    )
    if before_id is not None:
        query = query.where(AuditEntry.id < before_id)
    rows = await db.scalars(query)
    return [AuditRow.model_validate(row, from_attributes=True) for row in rows]


async def _count_by(
    db: Db, column: InstrumentedAttribute[str], where: list[ColumnElement[bool]]
) -> dict[str, int]:
    """``{value: rows}`` of ``column`` among the rows matching ``where``."""
    rows = await db.execute(select(column, func.count()).where(*where).group_by(column))
    return {value: count for value, count in rows}


@router.get("/audit/counts", response_model=AuditCounts)
async def count_audit(
    db: Db, outcome: OutcomeFilter = None, actor_kind: ActorKindFilter = None
) -> AuditCounts:
    """How many rows the filters match, and the counts behind each tab and chip."""
    per_outcome = await _count_by(db, AuditEntry.outcome, _where(None, actor_kind))
    per_kind = await _count_by(db, AuditEntry.actor_kind, _where(outcome, None))
    # Every row has an outcome, so the rows matching both filters are the
    # per-outcome counts (actor filter applied) of the chosen outcomes.
    total = sum(n for word, n in per_outcome.items() if not outcome or word in outcome)
    return AuditCounts(
        total=total,
        by_outcome={word: per_outcome.get(word, 0) for word in AUDIT_OUTCOMES},
        by_actor_kind={kind: per_kind.get(kind, 0) for kind in ACTOR_KINDS},
    )
