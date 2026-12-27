"""The change behind an accepted decision, for an ADR draft (ledger #47).

A decision is usually taken while code is written: a session proposes it,
works on a task, and the work lands in a pull request. The draft of the
decision's ADR is better for seeing that change, so before the model is
asked, Beacon looks for it, in this order (the first hit wins):

1. the operator named it in the Generate dialog: a pull request number, or
   a comparison ``base...head``; the repository is the held task's, else
   the project's only one;
2. the task the proposing session held when it recorded the entry (its
   assignment was claimed before the entry and released after it, or not
   yet): the task's pull request. The task's title, brief and result are
   kept whenever the task is found, even without a pull request;
3. the entry's own branch (``git_repo`` + ``git_branch``): the newest pull
   request from it;
4. the entry's own commit (``git_repo`` + ``git_commit``): what the commit
   adds to the default base branch.

Otherwise there is no change, and ``notes`` says so. Only the project's own
repositories are read: an entry's ``git_repo`` names one only when the
project owns it.

GitHub off, or GitHub failing, never fails the draft: what could not be
read becomes a note. Notes are Beacon's own words: they name repositories
the project owns and numbers, never text an agent, an author or GitHub
wrote (a branch from an entry, GitHub's error message).

The database is read in one short transaction that ends before the first
GitHub call: a slow GitHub never holds a connection's transaction open.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.board.branches import DEFAULT_BASE_BRANCH
from beacon.domain.reviews import valid_branch
from beacon.github.client import (
    Comparison,
    GitHubClient,
    GitHubError,
    GitHubUnavailable,
    PrFile,
    PullRequest,
)
from beacon.ledger.queries import Entry
from beacon.models import Assignment, ProjectRepo, Pull, Task

log = logging.getLogger(__name__)

How = Literal["manual", "task", "branch", "commit", "none"]

# How the operator writes a comparison: "base...head".
COMPARE_SEPARATOR: Final = "..."

GITHUB_OFF: Final = "the GitHub link is off: the change was not read"
NO_CHANGE: Final = (
    "no change was found: the proposing session held no task with a pull request,"
    " and the entry names no branch or commit of the project's repositories"
)
NO_REPOSITORY: Final = "the change was not read: the project has no repository"
SEVERAL_REPOSITORIES: Final = (
    "the change was not read: the project has several repositories and no task names one"
)
BAD_COMPARE: Final = (
    "the comparison was not read: it is not written base...head with branch names or commit ids"
)
NO_BRANCH_PULL: Final = "no pull request was found for the entry's branch"
FOREIGN_REPOSITORY: Final = "the entry's repository is not one of the project's: it was not read"


@dataclass(frozen=True, slots=True)
class ChangeTrail:
    how: How
    task_id: str | None = None
    task_title: str | None = None
    task_brief: str | None = None
    task_result: str | None = None
    repo: str | None = None
    pull_number: int | None = None
    pull_title: str | None = None
    pull_body: str | None = None
    base: str | None = None
    head: str | None = None
    head_sha: str | None = None
    commits: tuple[str, ...] = ()  # commit messages, oldest first
    files: tuple[PrFile, ...] = ()
    notes: tuple[str, ...] = ()  # Beacon's own words: what could not be read and why


@dataclass(frozen=True, slots=True)
class _HeldTask:
    task_id: str
    title: str
    brief: str
    result: str | None
    repo: str | None
    pr_number: int | None


@dataclass(slots=True)
class _Found:
    """The trail as it is put together."""

    task: _HeldTask | None
    notes: list[str] = field(default_factory=list)

    def trail(self, how: How, **fields: Any) -> ChangeTrail:
        task = self.task
        return ChangeTrail(
            how=how,
            task_id=task.task_id if task else None,
            task_title=task.title if task else None,
            task_brief=task.brief if task else None,
            task_result=task.result if task else None,
            notes=tuple(self.notes),
            **fields,
        )


async def resolve(
    db: AsyncSession,
    github: GitHubClient | None,
    project_id: str,
    accepted: Entry,
    proposal: Entry | None,
    *,
    pull: int | None = None,
    compare: str | None = None,
) -> ChangeTrail:
    """The change behind ``accepted`` (proposed by ``proposal``, when there
    was one). Call with no transaction open on ``db``; never raises for
    GitHub's sake."""
    proposer = proposal or accepted
    async with db.begin():  # one read transaction, ended before GitHub
        task = await _held_task(db, proposer.session_id, proposer.recorded_at)
        repos = await _project_repos(db, project_id)
    found = _Found(task)
    on = github is not None and github.configured

    if pull is not None or compare is not None:
        return await _manual(github if on else None, found, repos, pull, compare)

    if task is not None and task.repo is not None and task.pr_number is not None:
        if not on:
            return _off(found, "task")
        assert github is not None
        return await _pull(github, found, "task", task.repo, task.pr_number)

    # The entry's own place: the accepted entry, else the proposal.
    for entry in (accepted, proposal):
        if entry is None or entry.git_repo is None:
            continue
        if entry.git_branch is None and entry.git_commit is None:
            continue
        if entry.git_repo not in repos:
            found.notes.append(FOREIGN_REPOSITORY)
            continue
        if not on:
            return _off(found, "branch" if entry.git_branch else "commit")
        assert github is not None
        if entry.git_branch is not None:
            trail = await _branch(github, found, entry.git_repo, entry.git_branch)
            if trail is not None:
                return trail
        if entry.git_commit is not None:
            return await _commit(github, found, entry.git_repo, entry.git_commit)

    if task is not None:
        return found.trail("task", repo=task.repo)
    found.notes.append(NO_CHANGE)
    return found.trail("none")


# --- the database's share ----------------------------------------------------------------


async def _held_task(
    db: AsyncSession, session_id: str | None, recorded_at: datetime
) -> _HeldTask | None:
    """The task ``session_id`` held at ``recorded_at``: the attempt claimed
    at or before it and released at or after it (or still live); the latest
    claim when several overlap."""
    if session_id is None:
        return None
    row = (
        await db.execute(
            select(Task.task_id, Task.title, Task.brief, Task.result, Task.repo, Pull.number)
            .join(Assignment, Assignment.task_id == Task.task_id)
            .outerjoin(Pull, Pull.pull_id == Task.pull_id)
            .where(
                Assignment.session_id == session_id,
                Assignment.claimed_at <= recorded_at,
                or_(Assignment.released_at.is_(None), Assignment.released_at >= recorded_at),
            )
            .order_by(Assignment.claimed_at.desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    return _HeldTask(
        task_id=row.task_id,
        title=row.title,
        brief=row.brief,
        result=row.result,
        repo=row.repo,
        pr_number=row.number,
    )


async def _project_repos(db: AsyncSession, project_id: str) -> list[str]:
    return list(
        await db.scalars(
            select(ProjectRepo.remote_url_normalized)
            .where(ProjectRepo.project_id == project_id)
            .order_by(ProjectRepo.remote_url_normalized)
        )
    )


# --- GitHub's share ------------------------------------------------------------------------


async def _manual(
    github: GitHubClient | None,
    found: _Found,
    repos: list[str],
    pull: int | None,
    compare: str | None,
) -> ChangeTrail:
    """What the operator named in the Generate dialog."""
    if found.task is not None and found.task.repo is not None:
        repo = found.task.repo
    elif len(repos) == 1:
        repo = repos[0]
    else:
        found.notes.append(SEVERAL_REPOSITORIES if repos else NO_REPOSITORY)
        return found.trail("manual")
    span: tuple[str, str] | None = None
    if pull is None and compare is not None:
        span = _span(compare)
        if span is None:
            found.notes.append(BAD_COMPARE)
            return found.trail("manual", repo=repo)
    if github is None:
        return _off(found, "manual", repo=repo)
    if pull is not None:
        return await _pull(github, found, "manual", repo, pull)
    assert span is not None
    return await _compare(github, found, "manual", repo, *span)


def _span(compare: str) -> tuple[str, str] | None:
    """``(base, head)`` of ``base...head``, both branch names or commit ids."""
    base, separator, head = compare.strip().partition(COMPARE_SEPARATOR)
    if not separator or not valid_branch(base) or not valid_branch(head):
        return None
    return base, head


async def _pull(
    github: GitHubClient, found: _Found, how: How, repo: str, number: int
) -> ChangeTrail:
    try:
        pull = await github.get_pull(repo, number)
        files = await github.pull_files(repo, number)
        commits = await github.pull_commits(repo, number)
    except GitHubError as exc:
        found.notes.append(f"pull request #{number} of {repo} was not read: {_why(exc)}")
        return found.trail(how, repo=repo, pull_number=number)
    return _with_pull(found, how, repo, pull, files=tuple(files), commits=tuple(commits))


async def _branch(
    github: GitHubClient, found: _Found, repo: str, branch: str
) -> ChangeTrail | None:
    """The newest pull request from the entry's branch; None (with a note)
    when the branch has none, so the entry's commit may still be read."""
    try:
        pull = await github.find_pull(repo, branch)
        if pull is None:
            found.notes.append(NO_BRANCH_PULL)
            return None
        files = await github.pull_files(repo, pull.number)
        commits = await github.pull_commits(repo, pull.number)
    except GitHubError as exc:
        found.notes.append(f"the pull request of the entry's branch was not read: {_why(exc)}")
        return found.trail("branch", repo=repo)
    return _with_pull(found, "branch", repo, pull, files=tuple(files), commits=tuple(commits))


async def _commit(github: GitHubClient, found: _Found, repo: str, commit: str) -> ChangeTrail:
    return await _compare(github, found, "commit", repo, DEFAULT_BASE_BRANCH, commit)


async def _compare(
    github: GitHubClient, found: _Found, how: How, repo: str, base: str, head: str
) -> ChangeTrail:
    try:
        comparison: Comparison = await github.compare(repo, base, head)
    except GitHubError as exc:
        found.notes.append(f"the comparison in {repo} was not read: {_why(exc)}")
        return found.trail(how, repo=repo)
    return found.trail(
        how,
        repo=repo,
        base=base,
        head=head,
        head_sha=comparison.head_sha,
        commits=tuple(comparison.commits),
        files=tuple(comparison.files),
    )


def _with_pull(
    found: _Found,
    how: How,
    repo: str,
    pull: PullRequest,
    *,
    files: tuple[PrFile, ...],
    commits: tuple[str, ...],
) -> ChangeTrail:
    return found.trail(
        how,
        repo=repo,
        pull_number=pull.number,
        pull_title=pull.title,
        pull_body=pull.body,
        base=pull.base_ref,
        head=pull.head_ref,
        head_sha=pull.head_sha,
        commits=commits,
        files=files,
    )


def _off(found: _Found, how: How, *, repo: str | None = None) -> ChangeTrail:
    found.notes.append(GITHUB_OFF)
    return found.trail(how, repo=repo)


def _why(exc: GitHubError) -> str:
    """Why GitHub did not answer, in Beacon's words (GitHub's own message
    is not repeated: it may quote what an author wrote)."""
    log.info("change trail: a GitHub call failed: %s", exc)
    if isinstance(exc, GitHubUnavailable):
        return "GitHub is unavailable"
    if exc.status is not None:
        return f"GitHub answered HTTP {exc.status}"
    return "GitHub refused the request or answered unexpectedly"
