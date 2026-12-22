"""The panel's views of a ledger: counts, the digest preview and health
(panel user only)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from beacon import projects
from beacon.api.deps import Db, HumanPrincipal
from beacon.api.ledger.entries import TextQuery
from beacon.api.params import UrlText
from beacon.clock import utcnow
from beacon.kb import adr_drafts
from beacon.ledger import counts, digest, partitions, queries
from beacon.ledger.schema import EntryType

router = APIRouter(tags=["ledger"])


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


class LedgerHealth(BaseModel):
    # Proposals waiting for a decision (the panel's badge); not in archived
    # projects, like the review queue.
    pending_reviews: int
    # Status rows that landed in ephemeral_default: the ledger.partitions job
    # has not run for a while. Should be 0.
    default_partition_rows: int
    # ADR requests waiting for the operator: no draft yet, or a draft to
    # review (not in archived projects).
    adrs_awaiting: int


@router.get("/ledger/health", response_model=LedgerHealth)
async def ledger_health(db: Db, actor: HumanPrincipal) -> LedgerHealth:
    return LedgerHealth(
        pending_reviews=await queries.pending_review_count(db),
        default_partition_rows=await partitions.default_partition_rows(db),
        adrs_awaiting=await adr_drafts.awaiting_count(db),
    )
