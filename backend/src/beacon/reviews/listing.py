"""The list of pull requests: what Beacon holds of them, read from its database
alone (the sync keeps it current, ``github.sync``), so the page needs no GitHub.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.domain.checks import CiState
from beacon.domain.reviews import (
    UNKNOWN_REPO,
    Diff,
    FindingState,
    PrState,
    ReviewState,
    RunBrief,
    RunStatus,
    Severity,
)
from beacon.models import (
    CodeReview,
    GitHubRepo,
    ProjectRepo,
    Pull,
    ReviewFinding,
    ReviewRun,
    Task,
)
from beacon.reviews import run_rows

# Needs the pull request's ``GitHubRepo``, outer-joined: a repository the sync
# has not met yet is readable for all anyone knows.
_READABLE = and_(GitHubRepo.installed.is_not(False), Pull.repo.not_like(f"{UNKNOWN_REPO}%"))


ReviewedState = Literal["reviewing", "waiting", "done", "failed"]


@dataclass(frozen=True, slots=True)
class Reviewed:
    """The runs over one diff of a pull request: the present one, or, while it
    has none, the newest that has any."""

    diff: Diff
    # Runs on a machine, or waiting for the brief ...
    running: int
    # ... waiting for a machine, done, and failed (``run_rows.replaced`` ones aside).
    waiting: int
    done: int
    failed: int
    # The findings of the done ones that are open, and how many are high.
    open: int
    high: int

    @property
    def state(self) -> ReviewedState:
        if self.running:
            return "reviewing"
        if self.waiting:
            return "waiting"
        return "done" if self.done else "failed"


@dataclass(frozen=True, slots=True)
class ListedPull:
    pull: Pull
    # False: it is in a repository the GitHub App no longer sees, or that
    # Beacon cannot name, so nothing here can be done about it.
    readable: bool
    task_id: str | None
    # The newest review the operator submitted, and how the newest one by
    # Beacon's reviewers stands.
    review: CodeReview | None
    reviewed: Reviewed | None


@dataclass(frozen=True, slots=True)
class Unreachable:
    """A repository whose pull requests cannot be read, and why."""

    repo: str
    project_id: str | None
    reason: str


def current_ci(pull: Pull, *, readable: bool) -> dict[str, Any] | None:
    """The stored CI summary (``github.pulls.store_ci``) while it still speaks for
    the pull request; None is unknown, not passed.

    None when nothing was read for the present head and base, and for what the
    sync no longer reads: an open one out of reach, whose state may have changed,
    and a merged or closed one last seen with checks running, which would never end."""
    stored = pull.ci
    if stored is None or Diff(stored["head_sha"], stored["base_branch"]) != pull.diff:
        return None
    if pull.state == PrState.OPEN.value:
        return stored if readable else None
    return None if stored["state"] == CiState.PENDING else stored


async def list_pulls(
    db: AsyncSession,
    *,
    limit: int,
    state: PrState | None = None,
    project_id: str | None = None,
    no_project: bool = False,
    pull_id: str | None = None,
    number: int | None = None,
) -> tuple[list[ListedPull], bool]:
    """The pull requests, newest update first, at most ``limit``, and whether
    there are more. Three queries, however many pull requests there are.

    ``no_project`` keeps the ones of repositories no project owns."""
    query = (
        select(Pull, _READABLE, Task.task_id)
        .outerjoin(GitHubRepo, GitHubRepo.repo == Pull.repo)
        .outerjoin(Task, Task.pull_id == Pull.pull_id)
    )
    if state is not None:
        query = query.where(Pull.state == state.value)
    if project_id is not None:
        query = query.where(Pull.project_id == project_id)
    if no_project:
        query = query.where(Pull.project_id.is_(None))
    if pull_id is not None:
        query = query.where(Pull.pull_id == pull_id)
    if number is not None:
        query = query.where(Pull.number == number)
    order = (Pull.updated_at.desc(), Pull.pull_id)
    rows = (await db.execute(query.order_by(*order).limit(limit + 1))).all()
    shown = rows[:limit]
    ids = [pull.pull_id for pull, *_ in shown]
    # DISTINCT ON keeps the first row per pull request: the newest.
    reviews = await db.scalars(
        select(CodeReview)
        .ext(distinct_on(CodeReview.pull_id))
        .where(CodeReview.pull_id.in_(ids), CodeReview.state == ReviewState.SUBMITTED.value)
        .order_by(CodeReview.pull_id, CodeReview.created_at.desc(), CodeReview.review_id.desc())
    )
    review_of = {review.pull_id: review for review in reviews}
    reviewed = await _reviewed(db, ids)
    return [
        ListedPull(pull, readable, task_id, review_of.get(pull.pull_id), reviewed.get(pull.pull_id))
        for pull, readable, task_id in shown
    ], len(rows) > limit


async def _reviewed(db: AsyncSession, pull_ids: Sequence[str]) -> dict[str, Reviewed]:
    present = and_(ReviewRun.commit_sha == Pull.head_sha, ReviewRun.base_branch == Pull.base_branch)
    chosen = (
        select(ReviewRun.pull_id, ReviewRun.commit_sha, ReviewRun.base_branch)
        .join(Pull, Pull.pull_id == ReviewRun.pull_id)
        .ext(distinct_on(ReviewRun.pull_id))
        # Not the ones that read file by file, whose findings were not kept.
        .where(ReviewRun.pull_id.in_(pull_ids), ReviewRun.brief.is_not(None))
        .order_by(
            ReviewRun.pull_id,
            present.desc(),
            ReviewRun.created_at.desc(),
            ReviewRun.run_id.desc(),
        )
        .subquery()
    )
    # A row per finding, or one for a run without any: runs are counted apart.
    runs = func.count(ReviewRun.run_id.distinct())
    queued = ReviewRun.status == RunStatus.QUEUED.value
    for_brief = ReviewRun.brief == RunBrief.WAITING.value
    is_open = ReviewFinding.state == FindingState.OPEN.value
    rows = await db.execute(
        select(
            chosen.c.pull_id,
            chosen.c.commit_sha,
            chosen.c.base_branch,
            runs.filter(or_(ReviewRun.status == RunStatus.RUNNING.value, and_(queued, for_brief))),
            runs.filter(queued, ~for_brief),
            runs.filter(ReviewRun.status == RunStatus.DONE.value),
            runs.filter(ReviewRun.status == RunStatus.FAILED.value),
            func.count().filter(is_open),
            func.count().filter(is_open, ReviewFinding.severity == Severity.HIGH.value),
        )
        .join(
            ReviewRun,
            and_(
                ReviewRun.pull_id == chosen.c.pull_id,
                ReviewRun.commit_sha == chosen.c.commit_sha,
                ReviewRun.base_branch == chosen.c.base_branch,
                ReviewRun.brief.is_not(None),
            ),
        )
        .outerjoin(ReviewFinding, ReviewFinding.run_id == ReviewRun.run_id)
        .where(~run_rows.replaced())
        .group_by(chosen.c.pull_id, chosen.c.commit_sha, chosen.c.base_branch)
    )
    return {
        pull_id: Reviewed(Diff(commit_sha, base_branch), *counted)
        for pull_id, commit_sha, base_branch, *counted in rows
    }


async def count_pulls(db: AsyncSession) -> Sequence[tuple[str | None, PrState, int]]:
    """How many there are, ``(project_id, state, count)`` (project None: of
    repositories no project owns). An open one that cannot be read
    (``ListedPull.readable``) is not work, so it is not counted."""
    rows = await db.execute(
        select(Pull.project_id, Pull.state, func.count())
        .outerjoin(GitHubRepo, GitHubRepo.repo == Pull.repo)
        .where(or_(Pull.state != PrState.OPEN.value, _READABLE))
        .group_by(Pull.project_id, Pull.state)
    )
    return [(project_id, PrState(state), count) for project_id, state, count in rows]


async def last_checked(db: AsyncSession) -> datetime | None:
    """When a pull request was last read from GitHub."""
    return await db.scalar(select(func.max(Pull.checked_at)))


async def unreachable(db: AsyncSession) -> list[Unreachable]:
    """The repositories the last sync could not read (``github.sync``) and the
    operator may miss: a project's, or one with pull requests still open here."""
    rows = await db.execute(
        select(GitHubRepo.repo, ProjectRepo.project_id, GitHubRepo.error)
        .outerjoin(ProjectRepo, ProjectRepo.remote_url_normalized == GitHubRepo.repo)
        .where(
            GitHubRepo.error.is_not(None),
            GitHubRepo.repo.not_like(f"{UNKNOWN_REPO}%"),
            or_(
                GitHubRepo.installed,
                ProjectRepo.project_id.is_not(None),
                exists().where(Pull.repo == GitHubRepo.repo, Pull.state == PrState.OPEN.value),
            ),
        )
        .order_by(GitHubRepo.repo)
    )
    return [Unreachable(repo, project_id, error or "") for repo, project_id, error in rows]
