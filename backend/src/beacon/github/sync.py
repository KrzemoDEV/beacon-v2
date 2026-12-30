"""The pull requests of GitHub, followed by polling (docs/github.md).

Beacon is LAN-only and gets no webhooks, so two worker jobs keep its records
(``models.Pull``) current:

* ``github_pr_sync``, every ``BEACON_GITHUB_PR_POLL_SECONDS``: the open pull
  requests of every repository the GitHub App's installation sees, whether or
  not a project owns it. One stored as open and no longer listed is read once,
  to learn whether it was merged or closed.
* ``github_pr_link`` (payload ``{"task_id"}``), queued when a session reports
  its task ``done`` (which lands in ``review``): find the pull request of the
  task's branch, or open one when the branch was pushed without it. GitHub
  down: the job fails and the worker retries it later.

**What fails.** A repository that cannot be read does not stop the others and
is reported (``github_repos.error``), like a project's repository the App is
not installed on. That includes one GitHub gives no usable answer for (HTTP
5xx, a timeout), but two of those in a row are taken for GitHub being down.
That ends the run, and so does what no other request would survive: no token,
a used-up rate limit. The next period tries again, least recently tried
repository first, so a run that ends early starves nobody.

**A renamed or transferred repository** keeps GitHub's id; what is stored under
its old name moves to the new one before anything is read (``pulls.claim_name``).

**Tasks.** The agent pushes ``beacon/<task_id>`` and usually opens the pull
request itself. Beacon never trusts a link from the agent: a task gets the
newest pull request whose head is its branch *in the repository itself*. A
fork's branch can carry any name, a task's too, so it links nothing. After
each repository's list the sync links the tasks that are not finished, and
moves a task in review whose pull request is merged to ``done``. A task in
review that still has no open pull request is searched for one by one (a pull
request opened and closed between two polls, a branch without one), least
recently searched first, a bounded batch per run.

**What a run costs.** One request per 100 repositories and one per repository
(per 100 open pull requests), which GitHub does not count when nothing changed
(``GitHubClient``, the ETags); then one per pull request that left the list,
and one to three per task in review without an open pull request. The CI
state of the open ones costs two requests per pull request and two per base
branch, conditional too (``github.ci``).

Both do nothing while ``BEACON_GITHUB_ENABLED`` is off.
"""

import asyncio
import logging
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, and_, delete, func, or_, select, union, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from beacon import audit
from beacon.auth.principals import SYSTEM
from beacon.board import branches, leases
from beacon.board import tasks as board_tasks
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import Diff, PrState
from beacon.domain.tasks import TERMINAL_TASK_STATUSES, TaskStatus
from beacon.github import ci, pulls
from beacon.github.client import (
    HTTP_UNPROCESSABLE,
    MAX_REPOS,
    GitHubClient,
    GitHubError,
    GitHubUnanswered,
    PullRequest,
    Repository,
    ends_run,
    shared,
)
from beacon.models import GitHubRepo, ProjectRepo, Pull, Task
from beacon.worker.registry import JobContext, handler, periodic

log = logging.getLogger(__name__)

SYNC_JOB: Final = "github_pr_sync"
# Single requests per run (of a repository's pull requests that left the list,
# and of tasks to search for); the rest wait for the next run, least recently
# checked first, so each gets its turn. Not Final: tests lower it.
BATCH = 50
# A pull request Beacon opens: its body (the task's result), cut.
MAX_BODY_CHARS: Final = 4000
# Repositories in a row GitHub gave no usable answer for: then it is GitHub.
MAX_UNANSWERED: Final = 2
# CI is read last and cut off this long after the run started (the job has 300 s),
# so it never takes the time of the pull requests.
CI_DEADLINE_SECONDS: Final = 240

NOT_INSTALLED: Final = "the GitHub App is not installed on it"

# "@name" notifies a GitHub user or team, "#12" links (and "Fixes #12" closes)
# an issue, and so do "GH-12" and the address of an issue or pull request. The
# text is an agent's, so none may work: a zero-width joiner in the middle keeps it
# readable and makes GitHub ignore it.
_REFERENCE = re.compile(
    r"[@#](?=[A-Za-z0-9])"
    r"|(?:\bGH-|//[^\s/]+/[^\s/]+/[^\s/]+/(?:issues|pull)/)(?=[0-9])",
    re.IGNORECASE,
)
_ZERO_WIDTH_JOINER: Final = "\u200d"


class _LinkPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1, max_length=200)


@dataclass(frozen=True, slots=True)
class _Branch:
    """What the sync needs of a task, read before the GitHub calls."""

    task_id: str
    status: TaskStatus
    # What GitHub calls the task's repository now.
    repo: str
    base_branch: str
    work_branch: str
    title: str
    result: str | None


@dataclass(frozen=True, slots=True)
class _Found:
    pull: PullRequest | None
    opened: bool = False


def github_on(settings: Settings) -> bool:
    return settings.github_enabled


def neutralise(text: str) -> str:
    """``text`` with its @mentions and its references to issues and pull
    requests made inert on GitHub."""
    return _REFERENCE.sub(rf"\g<0>{_ZERO_WIDTH_JOINER}", text)


def pull_body(task_id: str, result: str | None) -> str:
    """The body of a pull request Beacon opens for a task."""
    body = neutralise(f"Beacon task {task_id}\n\n{result or ''}".rstrip())
    if len(body) > MAX_BODY_CHARS:
        body = body[: MAX_BODY_CHARS - 1] + "…"
    return body


async def sync_task(db: AsyncSession, client: GitHubClient, task: Task) -> None:
    """Find the pull request of ``task``'s branch (or open it) and store it.

    A task in ``review`` whose branch is on GitHub without a pull request
    gets one, from its branch into its base. ``pull_searched_at`` is stamped
    even when GitHub fails, so a task that keeps failing goes to the back of
    the sync's queue instead of starving the others.

    Like ``ai.summaries.summarize``, this ends its own transactions: no
    transaction (or row lock) is open during the GitHub calls, then one short
    transaction locks the task, writes and commits. Anything the caller left
    uncommitted in ``db`` is rolled back first. A task deleted meanwhile is
    nothing to store, and no pull request is opened for it.

    Raises:
        GitHubError: GitHub failed (``GitHubUnavailable``: it is down or
            misconfigured); the stamp is committed all the same.
    """
    if task.repo is None or task.base_branch is None or task.work_branch is None:
        return
    branch = _Branch(
        task_id=task.task_id,
        status=task.status,
        repo=await pulls.current_name(db, task.repo),
        base_branch=task.base_branch,
        work_branch=task.work_branch,
        title=task.title,
        result=task.result,
    )
    # End the read transaction: nothing is held while GitHub answers.
    await db.rollback()
    try:
        found = await _look_up(db, client, branch)
    except GitHubError:
        await _store(db, branch, _Found(None))
        await db.commit()
        raise
    await _store(db, branch, found)
    await db.commit()


async def _look_up(db: AsyncSession, client: GitHubClient, branch: _Branch) -> _Found:
    pull = await client.find_pull(branch.repo, branch.work_branch)
    if pull is not None or branch.status is not TaskStatus.REVIEW:
        return _Found(pull)
    if not await client.branch_exists(branch.repo, branch.work_branch):
        return _Found(None)
    # A pull request opened for a task deleted meanwhile would be written
    # nowhere: look once more before opening one (and hold nothing while
    # GitHub answers).
    exists = await db.scalar(select(Task.task_id).where(Task.task_id == branch.task_id))
    await db.rollback()
    if exists is None:
        return _Found(None)
    try:
        opened = await client.open_pull(
            branch.repo,
            head=branch.work_branch,
            base=branch.base_branch,
            title=neutralise(branch.title)[: pulls.MAX_TITLE_CHARS],
            body=pull_body(branch.task_id, branch.result),
        )
    except GitHubError as exc:
        if exc.status != HTTP_UNPROCESSABLE:
            raise
        # Most likely the agent (or another sync) opened it since the search:
        # link that one. Anything else is GitHub's refusal, passed on.
        pull = await client.find_pull(branch.repo, branch.work_branch)
        if pull is None:
            raise
        return _Found(pull)
    return _Found(opened, opened=True)


async def _store(db: AsyncSession, branch: _Branch, found: _Found) -> None:
    """Write what GitHub said, and point the task at it, under the task's row
    lock (the caller commits). A task deleted since the sync began is a normal
    outcome: its pull request is stored all the same."""
    task = await _lock(db, branch.task_id)
    if task is not None:
        task.pull_searched_at = utcnow()
    if found.pull is None:
        return
    await pulls.claim_name(db, branch.repo, found.pull.repo_id)
    changed = await pulls.store(db, branch.repo, [found.pull])
    await pulls.announce(db, changed)
    if task is None:
        return
    pull = await db.scalar(
        select(Pull)
        .where(Pull.repo == branch.repo, Pull.number == found.pull.number)
        .execution_options(populate_existing=True)
    )
    if pull is not None:
        await _link(db, task, pull, opened=found.opened, changed=pull.pull_id in changed)


async def _link(
    db: AsyncSession, task: Task, pull: Pull, *, opened: bool = False, changed: bool = False
) -> None:
    """Point ``task`` (locked) at ``pull``. A task in review whose pull request
    is merged goes to done, also when nothing else is new."""
    newly_linked = task.pull_id != pull.pull_id
    if newly_linked:
        task.pull_id = pull.pull_id
        audit.record(
            db,
            SYSTEM,
            "task.pr_opened" if opened else "task.pr_linked",
            target=task.task_id,
            payload={"number": pull.number, "url": pull.url},
            detail=audit.detail(pr=pull.number, state=pull.state),
        )
        await db.flush()
    if await leases.finish_merged(db, task) or newly_linked or changed:
        await board_tasks.announce(db, task)


async def _lock(db: AsyncSession, task_id: str) -> Task | None:
    return await db.scalar(
        select(Task)
        .where(Task.task_id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


@handler(branches.PR_LINK_JOB, timeout=120)
async def github_pr_link(ctx: JobContext) -> None:
    if not ctx.settings.github_enabled:
        return
    task_id = _LinkPayload.model_validate(ctx.payload).task_id
    task = await ctx.db.get(Task, task_id)
    if task is None:
        return  # deleted since the report: nothing to link
    await sync_task(ctx.db, shared(ctx.settings), task)


# --- the poll: every repository ------------------------------------------------------------


def _poll_interval(settings: Settings) -> float:
    return settings.github_pr_poll_seconds


@periodic(SYNC_JOB, every=_poll_interval, timeout=300, when=github_on)
async def github_pr_sync(ctx: JobContext) -> None:
    if not ctx.settings.github_enabled:
        return
    try:
        await _sync_all(ctx.db, shared(ctx.settings), ctx.settings)
    except GitHubError as exc:
        log.warning("pull request sync stopped, next try in one period: %s", exc.message)


async def _sync_all(db: AsyncSession, client: GitHubClient, settings: Settings) -> None:
    deadline = asyncio.get_running_loop().time() + CI_DEADLINE_SECONDS
    names = await _follow(db, settings, await client.installation_repos())
    every_name = [name for known in names.values() for name in known]
    to_search = (await db.scalars(_unlinked(every_name).limit(BATCH))).all()
    await db.commit()
    unanswered = 0
    listed: list[str] = []
    for repo, known in names.items():
        try:
            await _sync_repo(db, client, repo, known, to_search)
        except GitHubError as exc:
            if ends_run(exc):
                raise
            log.warning("the pull requests of %s were not read: %s", repo, exc.message)
            await _record_read(db, repo, exc.message)
            unanswered = unanswered + 1 if isinstance(exc, GitHubUnanswered) else 0
            if unanswered == MAX_UNANSWERED:
                raise
        else:
            await _record_read(db, repo, None)
            listed.append(repo)
            unanswered = 0
    await _read_checks(db, client, listed, deadline=deadline)


async def _sync_repo(
    db: AsyncSession,
    client: GitHubClient,
    repo: str,
    names: Collection[str],
    to_search: Sequence[str],
) -> None:
    """Store the open pull requests of ``repo``, learn what became of the ones
    no longer open, bring the tasks up to date, and look for the pull requests
    of the ``to_search`` tasks in it. No transaction is open while GitHub
    answers. ``names``: every name the repository has had.

    Raises:
        GitHubError: GitHub failed. One pull request it has no answer for is
            told only after the tasks had their turn.
    """
    listed = await client.open_pulls(repo)
    await _store_pulls(db, repo, listed)
    # At once: a pull request must not look like nobody's while the ones below
    # are read, or when reading them fails.
    await _update_tasks(db, repo, names)
    gone = await db.scalars(
        select(Pull.number)
        .where(
            Pull.repo == repo,
            Pull.state == PrState.OPEN.value,
            Pull.number.not_in([pull.number for pull in listed]),
        )
        .order_by(Pull.checked_at, Pull.number)
        .limit(BATCH)
    )
    numbers = gone.all()
    await db.commit()
    unanswered: GitHubUnanswered | None = None
    for number in numbers:
        try:
            pull = await client.get_pull(repo, number)
        except GitHubError as exc:
            # Marked first: one that never answers must not stay ahead of the others.
            await pulls.mark_checked(db, repo, [number])
            await db.commit()
            if ends_run(exc):
                raise
            if isinstance(exc, GitHubUnanswered):
                unanswered = exc
                break
            log.warning("pull request %s of %s was not read: %s", number, repo, exc.message)
        else:
            await _store_pulls(db, repo, [pull])
    if numbers:
        await _update_tasks(db, repo, names)
    await _search(db, client, names, to_search)
    if unanswered is not None:
        raise unanswered


async def _read_checks(
    db: AsyncSession, client: GitHubClient, repos: Sequence[str], *, deadline: float
) -> None:
    """Keep the CI state of the open pull requests of ``repos``, the longest
    unread first, at most ``BATCH`` of a repository. No transaction is open
    while GitHub answers.

    A request without an answer leaves that repository's other checks for the
    next run, ``MAX_UNANSWERED`` in a row the checks of all of them, and so does
    reaching ``deadline`` (event loop time).

    Raises:
        GitHubError: as ``ends_run``.
    """
    nth = func.row_number().over(
        partition_by=Pull.repo, order_by=(Pull.ci_checked_at.asc().nulls_first(), Pull.number)
    )
    ranked = (
        select(
            Pull.pull_id,
            Pull.repo,
            Pull.number,
            Pull.head_sha,
            Pull.base_branch,
            Pull.ci_checked_at,
            nth.label("nth"),
        )
        .where(Pull.repo.in_(repos), Pull.state == PrState.OPEN.value)
        .subquery()
    )
    rows = (
        await db.execute(
            select(ranked)
            .where(ranked.c.nth <= BATCH)
            .order_by(ranked.c.ci_checked_at.asc().nulls_first(), ranked.c.repo, ranked.c.number)
        )
    ).all()
    await db.commit()
    # Sources the App may not read, found out once a run.
    denied: set[str] = set()
    # Read once per base branch and run.
    required: dict[tuple[str, str], ci.Required] = {}
    silent: set[str] = set()
    # Pull requests in a row without an answer.
    unanswered = 0
    for row in rows:
        repo, number, base = row.repo, row.number, row.base_branch
        if repo in silent:
            continue
        try:
            async with asyncio.timeout_at(deadline):
                if (repo, base) not in required:
                    required[repo, base] = await ci.read_required(
                        client, repo, base, denied=denied, strict=True
                    )
                report = await ci.read(
                    client,
                    repo,
                    number,
                    row.head_sha,
                    required[repo, base],
                    denied=denied,
                    strict=True,
                )
        except TimeoutError:
            log.warning("out of time: the other checks are left for the next run")
            return
        except GitHubUnanswered as exc:
            log.warning("the checks of %s#%s were not read: %s", repo, number, exc.message)
            silent.add(repo)
            report = ci.unknown()
        except GitHubError as exc:
            if ends_run(exc):
                raise
            # A branch or commit Beacon does not accept: this one stays unknown.
            log.warning("the checks of %s#%s were not read: %s", repo, number, exc.message)
            report = ci.unknown()
        # Stored either way: one that never answers goes to the back of the queue.
        if await pulls.store_ci(db, row.pull_id, Diff(row.head_sha, base), report):
            await pulls.announce(db, [row.pull_id])
        await db.commit()
        unanswered = unanswered + 1 if repo in silent else 0
        if unanswered == MAX_UNANSWERED:
            return


async def _search(
    db: AsyncSession, client: GitHubClient, names: Collection[str], to_search: Sequence[str]
) -> None:
    """Look for the pull requests of the ``to_search`` tasks that are in the
    repository called ``names`` and still have none open."""
    for task_id in to_search:
        # populate_existing: the session may hold a copy from before the last commit.
        task = await db.scalar(
            select(Task)
            .where(Task.task_id.in_(_unlinked(names)), Task.task_id == task_id)
            .execution_options(populate_existing=True)
        )
        if task is None:
            continue
        try:
            await sync_task(db, client, task)
        except GitHubError as exc:
            if isinstance(exc, GitHubUnanswered) or ends_run(exc):
                raise
            log.warning("pull request sync of task %s failed: %s", task_id, exc.message)


async def _store_pulls(db: AsyncSession, repo: str, found: list[PullRequest]) -> None:
    """Store ``found`` and commit; the board shows a changed one's state too."""
    changed = await pulls.store(db, repo, found)
    await pulls.announce(db, changed)
    for task in (await db.scalars(select(Task).where(Task.pull_id.in_(changed)))).all():
        await board_tasks.announce(db, task)
    await db.commit()


async def _update_tasks(db: AsyncSession, repo: str, names: Collection[str]) -> None:
    """Link the tasks of ``repo`` (a task may still name it by an earlier one
    of ``names``) to the pull requests now stored, and finish the ones whose
    pull request is merged; one transaction per task."""
    linked = aliased(Pull)
    # DISTINCT ON keeps the first row per task: the newest pull request.
    to_link = (
        select(Task.task_id, Pull.pull_id)
        .ext(distinct_on(Task.task_id))
        .join(
            Pull,
            and_(
                Pull.repo == repo,
                Pull.head_branch == Task.work_branch,
                Pull.from_fork.is_(False),
                Pull.state == PrState.OPEN.value,
            ),
        )
        .outerjoin(linked, linked.pull_id == Task.pull_id)
        .where(
            Task.repo.in_(names),
            Task.status.not_in(TERMINAL_TASK_STATUSES),
            # A newer one than it has: the earlier was closed and replaced.
            or_(Task.pull_id.is_(None), linked.repo != repo, linked.number < Pull.number),
        )
        .order_by(Task.task_id, Pull.number.desc())
    )
    merged = (
        select(Task.task_id)
        .join(Pull, Pull.pull_id == Task.pull_id)
        .where(
            Pull.repo == repo,
            Pull.state == PrState.MERGED.value,
            Task.status == TaskStatus.REVIEW,
        )
    )
    links = (await db.execute(to_link)).all()
    await db.commit()
    for task_id, pull_id in links:
        task = await _lock(db, task_id)
        pull = await db.get(Pull, pull_id, populate_existing=True)
        # Looked up without a lock: the task may have moved on meanwhile.
        if (
            task is not None
            and pull is not None
            and task.repo in names
            and task.status not in TERMINAL_TASK_STATUSES
        ):
            await _link(db, task, pull)
        await db.commit()
    to_finish = (await db.scalars(merged)).all()
    await db.commit()
    for task_id in to_finish:
        task = await _lock(db, task_id)
        if task is not None and await leases.finish_merged(db, task):
            await board_tasks.announce(db, task)
        await db.commit()


def _unlinked(names: Collection[str]) -> Select[str]:
    """Tasks in review without an open pull request, in the repositories
    called ``names``, least recently searched first."""
    return (
        select(Task.task_id)
        .outerjoin(Pull, Pull.pull_id == Task.pull_id)
        .where(
            Task.status == TaskStatus.REVIEW,
            Task.work_branch.is_not(None),
            Task.repo.in_(names),
            or_(Task.pull_id.is_(None), Pull.state != PrState.OPEN.value),
        )
        .order_by(Task.pull_searched_at.asc().nulls_first(), Task.task_id)
    )


# --- the repositories ----------------------------------------------------------------------


async def _follow(
    db: AsyncSession, settings: Settings, repos: list[Repository]
) -> dict[str, list[str]]:
    """Bring ``github_repos`` up to date with ``repos``, everything the
    installation sees, and commit. Returns every name each of them has had, by
    its current one, least recently read first."""
    current = select(GitHubRepo).execution_options(populate_existing=True)
    known = {row.repo: row for row in await db.scalars(current)}
    for repo in repos:
        row = known.get(repo.name)
        # Asked before claim_name, which rewrites the row.
        other_default = row is None or row.default_branch != repo.default_branch
        if row is None or row.github_id != repo.github_id or not row.installed:
            await pulls.claim_name(db, repo.name, repo.github_id)
        if other_default:
            await db.execute(
                update(GitHubRepo)
                .where(GitHubRepo.repo == repo.name)
                .values(default_branch=repo.default_branch)
            )
    # A list cut at the limit does not tell what is missing from it.
    if len(repos) < MAX_REPOS:
        await _miss(db, settings, repos)
    await db.commit()
    names: dict[int | None, list[str]] = {}
    for name, github_id in await db.execute(select(GitHubRepo.repo, GitHubRepo.github_id)):
        names.setdefault(github_id, []).append(name)
    order = await db.scalars(
        current.where(GitHubRepo.installed).order_by(
            GitHubRepo.read_at.asc().nulls_first(), GitHubRepo.repo
        )
    )
    followed = {row.repo: names[row.github_id] for row in order}
    await db.commit()
    return followed


async def _miss(db: AsyncSession, settings: Settings, repos: list[Repository]) -> None:
    """Report the repositories Beacon has something of, a project, a task or a
    pull request, that the installation does not see; forget the rest (the
    caller commits). An earlier name of one it does see is not missing."""
    on_host = f"{settings.github_host.lower()}/"
    expected = set(
        await db.scalars(
            union(
                *(
                    select(column).where(column.startswith(on_host, autoescape=True))
                    for column in (ProjectRepo.remote_url_normalized, Task.repo)
                ),
                select(Pull.repo),
            )
        )
    )
    seen = {repo.github_id for repo in repos}
    absent = expected - {repo.name for repo in repos}
    current = select(GitHubRepo).execution_options(populate_existing=True)
    rows = {row.repo: row for row in await db.scalars(current)}
    changed = False
    for name in absent:
        row = rows.get(name)
        error = None if row is not None and row.github_id in seen else NOT_INSTALLED
        if row is None:
            db.add(GitHubRepo(repo=name, installed=False, error=error))
        elif row.installed or row.error != error:
            row.installed, row.error = False, error
        else:
            continue
        changed = True
    await db.flush()
    await db.execute(
        delete(GitHubRepo).where(GitHubRepo.repo.not_in(expected | {repo.name for repo in repos}))
    )
    if changed:
        await pulls.announce_all(db)


async def _record_read(db: AsyncSession, repo: str, error: str | None) -> None:
    """Remember that ``repo`` was tried and what came of it, and commit."""
    before = await db.scalar(select(GitHubRepo.error).where(GitHubRepo.repo == repo))
    await db.execute(
        update(GitHubRepo).where(GitHubRepo.repo == repo).values(error=error, read_at=utcnow())
    )
    if error != before:
        await pulls.announce_all(db)
    await db.commit()
