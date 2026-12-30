"""Merging a pull request from Beacon, once the operator approved it.

**Approved here, on the head commit.** The merge is offered while the pull
request is open (and no draft), the newest review the operator submitted from
Beacon approves its current head for its current base branch, no finished review
of that has a high finding open (one may have ended after the approval), no
required check has failed or is unfinished (``domain.checks``), and its
task, if it has one, is in ``review``. The request names the head commit and the
base branch the page showed, and the commit goes to
GitHub with the merge: a push after the page was read is refused (409), by
Beacon or, in the last moment, by GitHub, instead of merging unreviewed code.

**The merge ends the review.** Once GitHub merges, the pull request is read
again and stored, GitHub's own times included, like on every page view; that
moves its task from ``review`` to ``done`` (``board.leases.finish_merged``).
Like the rest of ``beacon.reviews``, no transaction is open while GitHub
answers.
"""

from dataclasses import replace
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.config import Settings
from beacon.domain.reviews import PrState, ReviewEvent, ReviewState
from beacon.domain.tasks import TaskStatus
from beacon.errors import BadGateway, Conflict
from beacon.github.client import GitHubClient, PullRequest
from beacon.models import CodeReview, Pull, Task
from beacon.reviews import run_rows
from beacon.reviews.service import (
    PULL_MERGED,
    BaseBranch,
    CommitSha,
    PrRef,
    check_human,
    check_shown,
    from_github,
    keep_checks,
    pr_ref,
    read_checks,
    read_pull,
    refresh,
)

PULL_CLOSED: Final = "the pull request is closed without merging"
PULL_DRAFT: Final = "the pull request is a draft: mark it ready for review on GitHub first"
NOT_IN_REVIEW: Final = "the task is not in review"
NOT_APPROVED: Final = "approve the pull request in Beacon first"
OLD_APPROVAL: Final = "the approval is for an older commit: review the new one first"
OTHER_BASE: Final = "the approval is not for this base branch: review the changes again first"
OPEN_FINDINGS: Final = "a review found a high finding since: dismiss it with a reason first"


class MergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The head commit the page showed: the one to merge.
    head_sha: CommitSha
    # The branch the page showed: the one to merge into.
    base_branch: BaseBranch


def refusal(
    pull: Pull,
    task: Task | None,
    approval: CodeReview | None,
    open_high: int,
    checks_refusal: str | None,
) -> str | None:
    """Why the pull request cannot be merged from Beacon now; None when it can.
    ``approval`` is its newest submitted review, ``open_high`` how many high
    findings of its current changes are open, ``checks_refusal`` what its checks
    say against it (``CiReport.refusal``)."""
    if pull.state == PrState.MERGED.value:
        return PULL_MERGED
    if pull.state == PrState.CLOSED.value:
        return PULL_CLOSED
    if pull.draft:
        return PULL_DRAFT
    # Before the approval: a red check is worth knowing before reviewing.
    if checks_refusal is not None:
        return checks_refusal
    if task is not None and task.status is not TaskStatus.REVIEW:
        return NOT_IN_REVIEW
    if approval is None or approval.event != ReviewEvent.APPROVE.value:
        return NOT_APPROVED
    if approval.commit_sha != pull.head_sha:
        return OLD_APPROVAL
    if approval.base_branch != pull.base_branch:
        return OTHER_BASE
    if open_high:
        return OPEN_FINDINGS
    return None


def newest_submitted(reviews: list[CodeReview]) -> CodeReview | None:
    """The newest submitted review of a newest-first list."""
    return next((r for r in reviews if r.state == ReviewState.SUBMITTED.value), None)


async def _newest_submitted(db: AsyncSession, pull_id: str) -> CodeReview | None:
    return await db.scalar(
        select(CodeReview)
        .where(CodeReview.pull_id == pull_id, CodeReview.state == ReviewState.SUBMITTED.value)
        .order_by(CodeReview.created_at.desc(), CodeReview.review_id.desc())
        .limit(1)
    )


async def merge(
    db: AsyncSession,
    actor: Principal,
    client: GitHubClient,
    pull_id: str,
    request: MergeIn,
    *,
    settings: Settings,
) -> None:
    """Merge the approved pull request; its task, if any, goes to done (the
    caller commits).

    Raises:
        Conflict: the open pull request is not what the request says was shown, the
            merge is not offered now (``refusal``), or as ``pr_ref``.
        NotFound: no such pull request.
        BadGateway: GitHub failed or refused the merge.
    """
    check_human(actor)
    ref = await pr_ref(db, settings, pull_id)
    found = await read_pull(client, ref)
    checks = await read_checks(client, ref, found)
    view = await refresh(db, ref, found)
    await keep_checks(db, ref, found, checks)
    reason = refusal(
        view.pull,
        view.task,
        await _newest_submitted(db, pull_id),
        await run_rows.open_high(db, pull_id, view.pull.diff),
        None if checks is None else checks.refusal,
    )
    # What GitHub said is kept, and nothing is held while it merges.
    await db.commit()
    if found.state is PrState.OPEN:
        check_shown(found, request.head_sha, request.base_branch)
    if reason is not None:
        raise Conflict(reason, code="not_mergeable")
    await from_github(client.merge_pull(ref.repo, ref.number, head_sha=found.head_sha))
    await refresh(db, ref, await _after_merge(client, ref, found))
    audit.record(
        db,
        actor,
        "review.merge",
        target=pull_id,
        payload={"pr": ref.number, "head_sha": found.head_sha, "base": found.base_ref},
        # The repository's name as Beacon normalised it (project_repos).
        detail=audit.detail(repo=ref.repo, pr=ref.number),
    )


async def _after_merge(client: GitHubClient, ref: PrRef, before: PullRequest) -> PullRequest:
    """The pull request GitHub just merged, with GitHub's own times. If it
    cannot be read (or GitHub is a moment behind itself), what was known plus
    the fact that it is merged; the next page view brings the times."""
    try:
        after = await read_pull(client, ref)
    except BadGateway:
        after = before
    return after if after.state is PrState.MERGED else replace(before, state=PrState.MERGED)
