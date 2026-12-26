"""The list of pull requests: what Beacon holds of them, read from its database
alone (the sync keeps it current, ``github.sync``), so the page needs no GitHub.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.domain.reviews import UNKNOWN_REPO, PrState, ReviewState
from beacon.models import CodeReview, GitHubRepo, ProjectRepo, Pull, ReviewRun, Task

# Needs the pull request's ``GitHubRepo``, outer-joined: a repository the sync
# has not met yet is readable for all anyone knows.
_READABLE = and_(GitHubRepo.installed.is_not(False), Pull.repo.not_like(f"{UNKNOWN_REPO}%"))


@dataclass(frozen=True, slots=True)
class ListedPull:
    pull: Pull
    # False: it is in a repository the GitHub App no longer sees, or that
    # Beacon cannot name, so nothing here can be done about it.
    readable: bool
    task_id: str | None
    # The newest review the operator submitted, and the newest model run.
    review: CodeReview | None
    run: ReviewRun | None


@dataclass(frozen=True, slots=True)
class Unreachable:
    """A repository whose pull requests cannot be read, and why."""

    repo: str
    project_id: str | None
    reason: str


async def list_pulls(
    db: AsyncSession,
    *,
    limit: int,
    state: PrState | None = None,
    project_id: str | None = None,
    no_project: bool = False,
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
    runs = await db.scalars(
        select(ReviewRun)
        .ext(distinct_on(ReviewRun.pull_id))
        .where(ReviewRun.pull_id.in_(ids))
        .order_by(ReviewRun.pull_id, ReviewRun.created_at.desc(), ReviewRun.run_id.desc())
    )
    review_of = {review.pull_id: review for review in reviews}
    run_of = {run.pull_id: run for run in runs}
    return [
        ListedPull(pull, readable, task_id, review_of.get(pull.pull_id), run_of.get(pull.pull_id))
        for pull, readable, task_id in shown
    ], len(rows) > limit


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
