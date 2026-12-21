"""Merging a task's pull request from Beacon, once the operator approved it.

**Approved here, on the head commit.** The merge is offered while the task
is in ``review``, its pull request is open, and the newest review the
operator submitted from Beacon approves the pull request's current head. The
head goes to GitHub with the merge, so a push after the page was read is
refused by GitHub (409) instead of merging unreviewed code.

**The merge ends the review.** Once GitHub merges, the task is refreshed
like on every page view, and a merged pull request moves the task from
``review`` to ``done`` (``board.leases.finish_merged``). Like the rest of
``beacon.reviews``, no transaction is open while GitHub answers.
"""

from dataclasses import replace
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import PrState, ReviewEvent, ReviewState
from beacon.domain.tasks import TaskStatus
from beacon.errors import Conflict
from beacon.github.client import GitHubClient, PullRequest
from beacon.models import CodeReview, Task
from beacon.reviews.service import PULL_MERGED, check_human, from_github, pr_ref, refresh

PULL_CLOSED: Final = "the pull request is closed without merging"
NOT_IN_REVIEW: Final = "the task is not in review"
NOT_APPROVED: Final = "approve the pull request in Beacon first"
OLD_APPROVAL: Final = "the approval is for an older commit: review the new one first"


def refusal(status: TaskStatus, pull: PullRequest, approval: CodeReview | None) -> str | None:
    """Why the pull request cannot be merged from Beacon now; None when it can.
    ``approval`` is the task's newest submitted review."""
    if pull.state is PrState.MERGED:
        return PULL_MERGED
    if pull.state is PrState.CLOSED:
        return PULL_CLOSED
    if status is not TaskStatus.REVIEW:
        return NOT_IN_REVIEW
    if approval is None or approval.event != ReviewEvent.APPROVE.value:
        return NOT_APPROVED
    if approval.commit_sha != pull.head_sha:
        return OLD_APPROVAL
    return None


def newest_submitted(reviews: list[CodeReview]) -> CodeReview | None:
    """The newest submitted review of a newest-first list."""
    return next((r for r in reviews if r.state == ReviewState.SUBMITTED.value), None)


async def _newest_submitted(db: AsyncSession, task_id: str) -> CodeReview | None:
    return await db.scalar(
        select(CodeReview)
        .where(CodeReview.task_id == task_id, CodeReview.state == ReviewState.SUBMITTED.value)
        .order_by(CodeReview.created_at.desc(), CodeReview.review_id.desc())
        .limit(1)
    )


async def merge(
    db: AsyncSession,
    actor: Principal,
    client: GitHubClient,
    task_id: str,
    *,
    settings: Settings,
) -> Task:
    """Merge the task's approved pull request; the task goes to done (the
    caller commits).

    Raises:
        Conflict: the merge is not offered now (``refusal``), or as ``pr_ref``.
        NotFound: no such task.
        BadGateway: GitHub failed or refused the merge.
    """
    check_human(actor)
    ref = await pr_ref(db, settings, task_id)
    pull = await from_github(client.get_pull(ref.repo, ref.number))
    task = await db.get(Task, ref.task_id, populate_existing=True)
    if task is None:
        raise Conflict(f"the task {task_id!r} is gone")
    reason = refusal(task.status, pull, await _newest_submitted(db, ref.task_id))
    # Nothing held while GitHub merges.
    await db.rollback()
    if reason is not None:
        raise Conflict(reason, code="not_mergeable")
    await from_github(client.merge_pull(ref.repo, ref.number, head_sha=pull.head_sha))
    merged = replace(pull, state=PrState.MERGED, merged_at=utcnow())
    task = await refresh(db, ref, merged)
    audit.record(
        db,
        actor,
        "review.merge",
        target=ref.task_id,
        payload={"pr": ref.number, "head_sha": pull.head_sha},
        detail=audit.detail(pr=ref.number),
    )
    return task
