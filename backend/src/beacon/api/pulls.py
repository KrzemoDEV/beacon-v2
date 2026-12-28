"""The list of pull requests, for the panel (the human principal only).

Read from Beacon's database: the worker keeps it current (``github.sync``).
The review of one pull request is in ``reviews.py``.
"""

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from beacon.api.deps import CurrentUser, Db, SettingsDep
from beacon.api.params import UrlText
from beacon.domain.checks import CiState
from beacon.domain.reviews import UNKNOWN_REPO, Diff, PrState, ReviewEvent
from beacon.models import CodeReview, Pull
from beacon.reviews import listing

router = APIRouter(prefix="/pulls", tags=["pulls"], dependencies=[CurrentUser])


class PullOut(BaseModel):
    """A pull request as Beacon last read it. The title, the author and the
    branch names are other people's text: shown as text."""

    model_config = ConfigDict(from_attributes=True)

    pull_id: str
    # A normalised remote, e.g. github.com/owner/name. None: Beacon does not
    # know which repository it is in, so it can only be listed.
    repo: str | None
    number: int
    # The project that owns the repository; None: no project.
    project_id: str | None
    title: str
    # None: the account is gone, or was not read yet.
    author: str | None
    url: str
    state: PrState
    draft: bool
    # The head branch is in another repository.
    from_fork: bool
    base_branch: str
    head_branch: str
    head_sha: str
    # GitHub's times.
    created_at: datetime
    updated_at: datetime
    # When it was merged; None unless the state is merged.
    merged_at: datetime | None
    # The task it was made for; None for a pull request without one.
    task_id: str | None = None

    @classmethod
    def build(cls, pull: Pull, task_id: str | None) -> "PullOut":
        out = cls.model_validate(pull)
        out.task_id = task_id
        if pull.repo.startswith(UNKNOWN_REPO):
            out.repo = None
        return out


class PullReviewOut(BaseModel):
    """The newest review the operator submitted from Beacon."""

    event: ReviewEvent
    # It is of another head commit or base branch than the pull request has now.
    outdated: bool
    submitted_at: datetime | None

    @classmethod
    def build(cls, review: CodeReview, now: Diff) -> "PullReviewOut":
        return cls(
            event=ReviewEvent(review.event),
            outdated=Diff(review.commit_sha, review.base_branch) != now,
            submitted_at=review.submitted_at,
        )


class PullReviewedOut(BaseModel):
    """The newest reviews by Beacon's reviewers, over one diff."""

    # reviewing: a run is on a machine or gets its brief written; waiting: for a
    # machine; done: none is open and at least one finished; failed: all did.
    state: Literal["reviewing", "waiting", "done", "failed"]
    # How many were started, how many of them are not over, and how many failed.
    # A failed one whose reviewer finished a later run is not counted. Only when
    # all finished do no findings mean that none was found.
    runs: int
    open_runs: int
    failed_runs: int
    # They read another head commit or base branch than the pull request has now.
    outdated: bool
    # Findings of the finished ones that are not dismissed, and the high ones.
    open: int
    high: int

    @classmethod
    def build(cls, found: listing.Reviewed, now: Diff) -> "PullReviewedOut":
        return cls(
            state=(
                "reviewing"
                if found.running
                else "waiting"
                if found.waiting
                else "done"
                if found.done
                else "failed"
            ),
            runs=found.running + found.waiting + found.done + found.failed,
            open_runs=found.running + found.waiting,
            failed_runs=found.failed,
            outdated=found.diff != now,
            open=found.open,
            high=found.high,
        )


class PullCiOut(BaseModel):
    """The checks of the head commit, as Beacon last read them."""

    state: CiState
    # A required check failed or has not finished.
    blocking: bool
    # The check the state is about and its page; None when none failed or runs.
    check: str | None
    url: str | None

    @classmethod
    def build(
        cls, stored: dict[str, Any] | None, now: Diff, state: PrState, *, readable: bool
    ) -> "PullCiOut | None":
        """None when nothing was read for the present head and base, and for what
        the sync no longer reads: an open one out of reach, whose state may have
        changed, and a merged or closed one last seen with checks running, which
        would never end."""
        if stored is None or Diff(stored["head_sha"], stored["base_branch"]) != now:
            return None
        if state is PrState.OPEN:
            if not readable:
                return None
        elif stored["state"] == CiState.PENDING:
            return None
        return cls.model_validate(stored)


class PullSummary(PullOut):
    # False: its repository is out of the GitHub App's reach or not known. An
    # open one is not counted then.
    readable: bool = True
    review: PullReviewOut | None = None
    reviewed: PullReviewedOut | None = None
    # None: not read yet for this head commit, which is unknown, not passed.
    ci: PullCiOut | None = None


class PullCounts(BaseModel):
    # None: repositories no project owns.
    project_id: str | None
    open: int = 0
    merged: int = 0
    closed: int = 0


class UnreachableRepo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    repo: str
    project_id: str | None
    # Why its pull requests are not read, for the operator.
    reason: str


class PullsOut(BaseModel):
    # False: BEACON_GITHUB_ENABLED is off, so nothing is read from GitHub.
    github_enabled: bool
    # Newest update first.
    pulls: list[PullSummary]
    # True when there are more than the limit.
    more: bool
    # Every pull request Beacon holds, whatever the filters, but the open ones
    # that are not readable: one row per project.
    counts: list[PullCounts]
    # When one was last read from GitHub.
    checked_at: datetime | None
    # Repositories whose pull requests cannot be read: a project's repository
    # the GitHub App is not installed on, or one GitHub refused.
    unreachable: list[UnreachableRepo]


def _summary(row: listing.ListedPull) -> PullSummary:
    now = row.pull.diff
    out = PullSummary.model_validate(PullOut.build(row.pull, row.task_id), from_attributes=True)
    out.readable = row.readable
    out.review = None if row.review is None else PullReviewOut.build(row.review, now)
    out.reviewed = None if row.reviewed is None else PullReviewedOut.build(row.reviewed, now)
    out.ci = PullCiOut.build(row.pull.ci, now, PrState(row.pull.state), readable=row.readable)
    return out


@router.get("")
async def list_pulls(
    db: Db,
    settings: SettingsDep,
    state: PrState | None = None,
    project_id: Annotated[UrlText | None, Query(max_length=200)] = None,
    no_project: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> PullsOut:
    """The pull requests of every repository the GitHub App sees, newest
    update first, each with your newest review and how Beacon's stand.
    ``no_project`` keeps the ones of repositories no project owns."""
    rows, more = await listing.list_pulls(
        db, limit=limit, state=state, project_id=project_id, no_project=no_project
    )
    counted: defaultdict[str | None, dict[str, int]] = defaultdict(dict)
    for owner, pull_state, count in await listing.count_pulls(db):
        counted[owner][pull_state.value] = count
    return PullsOut(
        github_enabled=settings.github_enabled,
        pulls=[_summary(row) for row in rows],
        more=more,
        counts=[PullCounts(project_id=owner, **by_state) for owner, by_state in counted.items()],
        checked_at=await listing.last_checked(db),
        unreachable=(
            [UnreachableRepo.model_validate(r) for r in await listing.unreachable(db)]
            if settings.github_enabled
            else []
        ),
    )
