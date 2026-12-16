"""Quarantine: hide a machine's or a session's entries from every agent
(panel user only)."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Path, status
from pydantic import BaseModel
from pydantic import Field as PydanticField
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.api.deps import Db, HumanPrincipal
from beacon.api.params import UrlText
from beacon.ledger import review
from beacon.models import LedgerQuarantine, Project

router = APIRouter(tags=["ledger"])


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


async def _quarantines_out(
    db: AsyncSession, rows: Sequence[LedgerQuarantine]
) -> list[QuarantineOut]:
    """``rows`` with their project's slug, looked up in one query for all of them."""
    project_ids = {row.project_id for row in rows if row.project_id is not None}
    slugs: dict[str, str] = {}
    if project_ids:
        found = await db.execute(
            select(Project.project_id, Project.slug).where(Project.project_id.in_(project_ids))
        )
        slugs = {project_id: slug for project_id, slug in found}
    return [
        QuarantineOut(
            quarantine_id=row.quarantine_id,
            project=slugs.get(row.project_id) if row.project_id is not None else None,
            source_kind=row.source_kind,
            source_id=row.source_id,
            reason=row.reason,
            created_at=row.created_at,
            lifted_at=row.lifted_at,
        )
        for row in rows
    ]


async def _quarantine_out(db: AsyncSession, row: LedgerQuarantine) -> QuarantineOut:
    [out] = await _quarantines_out(db, [row])
    return out


@router.get("/ledger/quarantine", response_model=list[QuarantineOut])
async def list_quarantines(
    db: Db, actor: HumanPrincipal, include_lifted: bool = False
) -> list[QuarantineOut]:
    query = select(LedgerQuarantine).order_by(LedgerQuarantine.created_at.desc())
    if not include_lifted:
        query = query.where(LedgerQuarantine.lifted_at.is_(None))
    return await _quarantines_out(db, (await db.scalars(query)).all())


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
