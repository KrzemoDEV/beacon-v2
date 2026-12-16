"""The human's verdicts on ledger entries (accept, reject, retract) and the
review queue of proposals waiting for one."""

from typing import Annotated

from fastapi import APIRouter, Path
from pydantic import BaseModel
from pydantic import Field as PydanticField

from beacon import projects
from beacon.api.deps import Db, HumanPrincipal
from beacon.api.kb import Kb
from beacon.api.ledger.principal import LedgerPrincipal
from beacon.api.params import UrlText
from beacon.ledger import links, queries, review
from beacon.ledger.links import EntryLinks
from beacon.ledger.queries import Entry
from beacon.ledger.schema import DECIDABLE
from beacon.ledger.views import EntryOut, entry_out, one_out

router = APIRouter(tags=["ledger"])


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
