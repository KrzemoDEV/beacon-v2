"""What the runs of a review found, and what the operator makes of it.

A finding is ``open`` until the operator dismisses it. An open high one, of a
finished review of the current head, stands in the way of an approval and a
merge: the author fixes it (a new head), or the operator dismisses it and says
why. Medium and low ones never block. Only the operator dismisses and reopens,
never a machine or a session.

**Sent with a request for changes**, a finding on a line of the diff becomes a
comment there. GitHub takes none anywhere else, so the others go into the
review's text with their place. Its words are a model's over untrusted code:
@mentions and #references in them are made inert.

Nothing here commits.
"""

from collections.abc import Collection, Sequence
from typing import Annotated, Final

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.domain.reviews import CommentSide, Diff, FindingState, RunStatus, Severity
from beacon.errors import Conflict, NotFound, Unprocessable
from beacon.github import pulls
from beacon.github.client import PrFile, ReviewCommentIn
from beacon.github.sync import neutralise
from beacon.models import ReviewFinding, ReviewRun
from beacon.reviews import run_rows
from beacon.reviews.service import check_human, commentable

MAX_REASON_CHARS: Final = 2_000
MAX_LISTED: Final = 1_000
# GitHub refuses a review whose text is longer than 65,536 characters.
MAX_REVIEW_CHARS: Final = 60_000

REASON_NEEDED: Final = "a high finding is dismissed with a reason only: say why it does not hold"
NOT_SENDABLE: Final = (
    "a finding you ticked was dismissed, or is of another commit: nothing was sent; "
    "look at the findings again"
)

# The worst first, then in the order the reviewer gave them.
_ORDER: Final = (
    case({s.value: rank for rank, s in enumerate(Severity)}, value=ReviewFinding.severity),
    ReviewRun.created_at,
    ReviewFinding.position,
)


def _reason(value: str) -> str:
    if "\x00" in value:
        raise ValueError("text must not contain NUL characters")
    return value.strip()


class DismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Why it does not hold, or is accepted. A high finding needs one.
    reason: Annotated[str, Field(max_length=MAX_REASON_CHARS), AfterValidator(_reason)] = ""


async def of_diff(db: AsyncSession, pull_id: str, diff: Diff) -> list[ReviewFinding]:
    """The findings of the finished runs over ``diff``, the worst first."""
    rows = await db.scalars(
        select(ReviewFinding)
        .join(ReviewRun, ReviewRun.run_id == ReviewFinding.run_id)
        .where(
            ReviewRun.pull_id == pull_id,
            run_rows.over(diff),
            ReviewRun.status == RunStatus.DONE.value,
        )
        .order_by(*_ORDER)
        .limit(MAX_LISTED)
    )
    return list(rows)


async def dismiss(
    db: AsyncSession, actor: Principal, pull_id: str, finding_id: str, request: DismissIn
) -> ReviewFinding:
    """
    Raises:
        NotFound: no such finding on the pull request.
        Unprocessable: a high finding without a reason.
    """
    check_human(actor)
    finding = await _locked(db, pull_id, finding_id)
    if finding.severity == Severity.HIGH.value and not request.reason:
        raise Unprocessable(REASON_NEEDED)
    finding.state = FindingState.DISMISSED.value
    finding.reason = request.reason or None
    finding.dismissed_at = utcnow()
    await _changed(db, actor, pull_id, finding, "dismissed")
    return finding


async def reopen(
    db: AsyncSession, actor: Principal, pull_id: str, finding_id: str
) -> ReviewFinding:
    """
    Raises:
        NotFound: no such finding on the pull request.
    """
    check_human(actor)
    finding = await _locked(db, pull_id, finding_id)
    finding.state = FindingState.OPEN.value
    finding.reason = None
    finding.dismissed_at = None
    await _changed(db, actor, pull_id, finding, "reopened")
    return finding


async def _locked(db: AsyncSession, pull_id: str, finding_id: str) -> ReviewFinding:
    finding = await db.scalar(
        select(ReviewFinding)
        .join(ReviewRun, ReviewRun.run_id == ReviewFinding.run_id)
        .where(ReviewFinding.finding_id == finding_id, ReviewRun.pull_id == pull_id)
        .with_for_update(of=ReviewFinding)
        .execution_options(populate_existing=True)
    )
    if finding is None:
        raise NotFound(f"no finding {finding_id!r} on pull request {pull_id!r}")
    return finding


async def _changed(
    db: AsyncSession, actor: Principal, pull_id: str, finding: ReviewFinding, change: str
) -> None:
    audit.record(
        db,
        actor,
        "review.finding",
        target=finding.finding_id,
        payload={"pull_id": pull_id, "change": change, "reason": finding.reason},
        # Neither the finding nor the reason: a model's words, and the owner's.
        detail=audit.detail(
            "reason given" if finding.reason else None,
            change=change,
            pull=pull_id,
            severity=finding.severity,
        ),
    )
    await pulls.announce(db, [pull_id])


# --- sending them --------------------------------------------------------------------------


async def to_send(
    db: AsyncSession, pull_id: str, diff: Diff, finding_ids: Collection[str]
) -> list[ReviewFinding]:
    """The findings the operator ticked, the worst first.

    Raises:
        Conflict: one of them is dismissed, or not one of these changes'.
    """
    rows = await db.scalars(
        select(ReviewFinding)
        .join(ReviewRun, ReviewRun.run_id == ReviewFinding.run_id)
        .where(
            ReviewFinding.finding_id.in_(finding_ids),
            ReviewFinding.state == FindingState.OPEN.value,
            ReviewRun.pull_id == pull_id,
            run_rows.over(diff),
        )
        .order_by(*_ORDER)
    )
    found = list(rows)
    if len(found) != len(set(finding_ids)):
        raise Conflict(NOT_SENDABLE, code="findings_changed")
    return found


def as_review(
    findings: Sequence[ReviewFinding], files: Sequence[PrFile], body: str | None
) -> tuple[str | None, list[ReviewCommentIn]]:
    """The review's text and its line comments, for ``findings`` beside the
    operator's own ``body``.

    Raises:
        Unprocessable: the text is longer than GitHub takes.
    """
    lines = {file.path: commentable(file)[CommentSide.RIGHT] for file in files}
    comments: list[ReviewCommentIn] = []
    elsewhere: list[str] = []
    for finding in findings:
        words = neutralise(f"**{finding.title}** ({finding.severity})\n\n{finding.failure}")
        if finding.line in lines.get(finding.file, ()):
            comments.append(ReviewCommentIn(finding.file, finding.line, CommentSide.RIGHT, words))
        else:
            place = finding.file.replace("`", "'") + (f":{finding.line}" if finding.line else "")
            elsewhere.append(f"`{neutralise(place)}`: {words}")
    text = "\n\n".join([*([body] if body else []), *elsewhere]) or None
    if text is not None and len(text) > MAX_REVIEW_CHARS:
        raise Unprocessable(
            "the findings outside the diff are too long for one review: untick a few"
        )
    return text, comments
