"""Submitting the operator's drafts to GitHub as one review.

**One review, the operator's words.** Every draft on the pull request's
current head commit goes, as one GitHub review, as it was written. A request
for changes takes the findings the operator left ticked along
(``findings.py``). A refused review is stored as ``failed`` with GitHub's
reason, and its drafts stay drafts.

**No approval over an open high finding** of a finished review of that diff: it is
fixed, or dismissed with a reason.

**Of the diff the operator saw.** The request names the head commit and the base
branch the page showed. When the author pushed since, or sent the pull request to
another branch, nothing is claimed or sent: an approval must not land on code
nobody read.

**One submit at a time, without a lock across GitHub's answer.** Nothing may
be held while GitHub answers, so the submit claims its turn in the database
instead, in three steps:

1. A short transaction stores the review as ``pending`` and commits. A
   partial unique index allows one pending review per pull request: a second submit
   at the same moment fails on it and is refused (409), before it sends
   anything.
2. GitHub is called, no transaction open.
3. A second short transaction moves the review to ``submitted`` (and its
   drafts with it) or ``failed`` (the drafts stay drafts); the caller
   commits it.

A process that dies between 1 and 3 leaves a pending review behind; once it
is ``PENDING_STALE_AFTER`` old, the next submit marks it failed, so it never
blocks the pull request for good.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import (
    CommentSide,
    CommentState,
    Diff,
    PrState,
    ReviewEvent,
    ReviewState,
)
from beacon.errors import Conflict, Unprocessable
from beacon.github import pulls
from beacon.github.client import (
    GitHubClient,
    GitHubError,
    PrFile,
    PullRequest,
    ReviewCommentIn,
    SubmittedReview,
)
from beacon.ids import new_id
from beacon.models import CodeReview, ReviewComment, ReviewFinding
from beacon.reviews import findings, run_rows
from beacon.reviews.service import (
    PULL_MERGED,
    BaseBranch,
    CommentBody,
    CommitSha,
    PrRef,
    check_human,
    check_shown,
    pr_ref,
    read_pull,
    read_with_files,
    refresh,
)

# Far longer than one call to GitHub may take (its deadline is 20 s): a
# pending review this old belongs to a submit that died.
PENDING_STALE_AFTER: Final = timedelta(minutes=10)
STALE_PENDING_ERROR: Final = (
    "the submit stopped before GitHub's answer was recorded; check the pull request on "
    "GitHub before submitting again"
)
OPEN_FINDINGS: Final = (
    "a finished review of these changes has a high finding still open: "
    "dismiss it with a reason, or request changes"
)
SUBMIT_IN_FLIGHT: Final = "a review of this pull request is being submitted; wait for it to finish"


class SubmitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: ReviewEvent
    # The head commit the page showed: the one the verdict is about.
    head_sha: CommitSha
    # The branch it was shown against.
    base_branch: BaseBranch
    # The review's own text, sent as written. An approval needs none.
    body: CommentBody | None = None
    # The open findings that go with a request for changes.
    finding_ids: Annotated[list[str], Field(max_length=findings.MAX_LISTED)] = []

    @model_validator(mode="after")
    def _findings_ask_for_changes(self) -> Self:
        if self.finding_ids and self.event is not ReviewEvent.REQUEST_CHANGES:
            raise ValueError("findings are sent with a request for changes only")
        return self


@dataclass(frozen=True, slots=True)
class _Claim:
    """A pending review and what goes to GitHub with it."""

    review_id: str
    # The operator's text, and the findings GitHub takes no comment for.
    body: str | None
    comments: list[ReviewCommentIn]
    # The drafts sent: they become ``submitted`` when GitHub takes the review.
    draft_ids: list[str]
    # The findings sent: they remember the review, and stay open.
    finding_ids: list[str]


async def submit(
    db: AsyncSession,
    actor: Principal,
    client: GitHubClient,
    pull_id: str,
    request: SubmitIn,
    *,
    settings: Settings,
) -> CodeReview:
    """Post the current head's drafts as one GitHub review and record it.

    Commits the pending review itself (step 1 of the module docstring); the
    outcome is left for the caller to commit. A refusal by GitHub is an
    outcome too: the returned review is ``failed`` with GitHub's reason, and
    the drafts stay drafts.

    Raises:
        Unprocessable: a comment or a request for changes with nothing to say.
        Conflict: another submit of this one is in flight, the pull request is
            merged or not what the request says was shown, an approval meets an
            open high finding, or a finding to send is not open (nothing is
            sent); or as ``page``.
        NotFound, BadGateway: as ``page`` (reading the pull request).
    """
    check_human(actor)
    ref = await pr_ref(db, settings, pull_id)
    files: list[PrFile] = []
    if request.finding_ids:
        # Which of them sit on a line of the diff.
        pull, files = await read_with_files(client, ref)
    else:
        pull = await read_pull(client, ref)
    if pull.state is PrState.MERGED:
        raise Conflict(PULL_MERGED, code="pull_request_merged")
    check_shown(pull, request.head_sha, request.base_branch)
    claim = await _claim(db, actor, ref, pull, request, files)
    try:
        outcome: SubmittedReview | GitHubError = await client.submit_review(
            ref.repo,
            ref.number,
            commit_sha=pull.head_sha,
            event=request.event,
            body=claim.body,
            comments=claim.comments,
        )
    except GitHubError as exc:
        outcome = exc
    return await _record(db, actor, ref, pull, claim, outcome)


async def _claim(
    db: AsyncSession,
    actor: Principal,
    ref: PrRef,
    pull: PullRequest,
    request: SubmitIn,
    files: list[PrFile],
) -> _Claim:
    """Store the review as ``pending`` and commit (step 1).

    Raises:
        Unprocessable: nothing to say (see ``submit``).
        Conflict: another review of the pull request is pending, or the
            findings do not allow this one.
    """
    await _fail_stale_pending(db, ref.pull_id)
    shown = Diff(pull.head_sha, pull.base_ref)
    if request.event is ReviewEvent.APPROVE and await run_rows.open_high(db, ref.pull_id, shown):
        raise Conflict(OPEN_FINDINGS, code="open_findings")
    drafts = await _current_drafts(db, ref, pull.head_sha)
    found = await findings.to_send(db, ref.pull_id, shown, request.finding_ids)
    if request.event is not ReviewEvent.APPROVE and not (request.body or drafts or found):
        raise Unprocessable(
            "a comment or a request for changes needs a text, a finding or at least one "
            "draft on the pull request's current commit"
        )
    body, comments = findings.as_review(found, files, request.body)
    claim = _Claim(
        review_id=new_id(),
        body=body,
        comments=[*(_outgoing(c) for c in drafts), *comments],
        draft_ids=[c.comment_id for c in drafts],
        finding_ids=[f.finding_id for f in found],
    )
    db.add(
        CodeReview(
            review_id=claim.review_id,
            pull_id=ref.pull_id,
            commit_sha=pull.head_sha,
            base_branch=pull.base_ref,
            event=request.event.value,
            body=request.body,
            state=ReviewState.PENDING.value,
            actor_kind=actor.kind,
            actor_id=actor.id,
            created_at=utcnow(),
        )
    )
    try:
        # The insert waits for a concurrent submit's pending row to commit,
        # then fails on uq_code_reviews_one_pending.
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise Conflict(SUBMIT_IN_FLIGHT, code="submit_in_flight") from None
    await db.commit()
    return claim


async def _fail_stale_pending(db: AsyncSession, pull_id: str) -> None:
    """Fail the reviews pending longer than ``PENDING_STALE_AFTER``:
    their process died before GitHub answered (the caller commits)."""
    await db.execute(
        update(CodeReview)
        .where(
            CodeReview.pull_id == pull_id,
            CodeReview.state == ReviewState.PENDING.value,
            CodeReview.created_at < utcnow() - PENDING_STALE_AFTER,
        )
        .values(state=ReviewState.FAILED.value, error=STALE_PENDING_ERROR)
    )


async def _current_drafts(db: AsyncSession, ref: PrRef, head_sha: str) -> list[ReviewComment]:
    rows = await db.scalars(
        select(ReviewComment)
        .where(
            ReviewComment.pull_id == ref.pull_id,
            ReviewComment.commit_sha == head_sha,
            ReviewComment.state == CommentState.DRAFT.value,
        )
        .order_by(ReviewComment.created_at, ReviewComment.comment_id)
    )
    return list(rows)


def _outgoing(comment: ReviewComment) -> ReviewCommentIn:
    return ReviewCommentIn(
        path=comment.path, line=comment.line, side=CommentSide(comment.side), body=comment.body
    )


async def _record(
    db: AsyncSession,
    actor: Principal,
    ref: PrRef,
    pull: PullRequest,
    claim: _Claim,
    outcome: SubmittedReview | GitHubError,
) -> CodeReview:
    """Move the pending review to what GitHub answered, with its audit row
    (step 3; the caller commits)."""
    await refresh(db, ref, pull)
    review = await db.scalar(
        select(CodeReview)
        .where(CodeReview.review_id == claim.review_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if review is None:
        raise Conflict(f"the review {claim.review_id!r} is gone")
    # Written even if a later submit took it for stale meanwhile: GitHub's
    # answer is the truth about what is on the pull request.
    if isinstance(outcome, SubmittedReview):
        review.state = ReviewState.SUBMITTED.value
        review.github_review_id = outcome.review_id
        review.github_url = outcome.url
        review.error = None
        review.submitted_at = utcnow()
        await _mark_submitted(db, review, claim)
    else:
        review.state = ReviewState.FAILED.value
        review.error = outcome.message
    submitted = review.state == ReviewState.SUBMITTED.value
    audit.record(
        db,
        actor,
        "review.submit",
        target=review.review_id,
        payload={"pull_id": ref.pull_id, "event": review.event, "state": review.state},
        outcome="ok" if submitted else "error",
        # Not GitHub's error text: Beacon's words for what happened.
        detail=audit.detail(
            None if submitted else "github did not take the review",
            pull=ref.pull_id,
            event=review.event,
            state=review.state,
        ),
    )
    await pulls.announce(db, [ref.pull_id])
    return review


async def _mark_submitted(db: AsyncSession, review: CodeReview, claim: _Claim) -> None:
    # Every comment GitHub took, even one edited or discarded while the
    # review was on its way: it is on GitHub now.
    await db.execute(
        update(ReviewComment)
        .where(ReviewComment.comment_id.in_(claim.draft_ids))
        .values(
            state=CommentState.SUBMITTED.value,
            review_id=review.review_id,
            submitted_at=review.submitted_at,
            updated_at=review.submitted_at,
        )
    )
    await db.execute(
        update(ReviewFinding)
        .where(ReviewFinding.finding_id.in_(claim.finding_ids))
        .values(review_id=review.review_id)
    )
