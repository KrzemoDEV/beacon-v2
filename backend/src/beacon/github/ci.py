"""Reading the checks of a commit: check runs, commit statuses and which of
them the base branch requires (``domain.checks`` judges them).

Each of the three is a permission of its own, and an installation may not have
accepted it: what cannot be read is named in ``CiReport.unread``, never taken
for passed. Only an error no other request would survive (``ends_run``) is
raised, and for the sync (``strict``) an unanswered request.

All requests are conditional (``ETag``), so re-reading unchanged checks costs
none of GitHub's hourly limit.
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from beacon.domain.checks import Check, CheckState, CiReport, CiSource
from beacon.github.client import (
    HTTP_FORBIDDEN,
    MAX_CHECKS,
    CheckRun,
    CommitStatus,
    GitHubClient,
    GitHubError,
    GitHubUnanswered,
    RequiredCheck,
    WorkflowRun,
    ends_run,
)
from beacon.text import visible_line

log = logging.getLogger(__name__)

MAX_NAME_CHARS: Final = 200
# Conclusions of a completed check run that satisfy a required check.
_PASSED: Final = frozenset({"success", "neutral"})


@dataclass(frozen=True, slots=True)
class Required:
    checks: tuple[RequiredCheck, ...]
    # False: rulesets or branch protection could not be read, so there may be more.
    complete: bool


# The key in ``denied`` for the Actions runs. Not a ``CiSource``: without them
# the report is still complete, only less precise.
_WORKFLOW_RUNS: Final = "workflow_runs"


async def _try[T](call: Awaitable[T]) -> T | GitHubError:
    try:
        return await call
    except GitHubError as exc:
        log.info("CI was not read: %s", exc.message)
        return exc


def _raise_fatal(*answers: object, unanswered: bool) -> None:
    """Raise the answer that ends a sync run, and with ``unanswered`` also one
    GitHub did not give (a timeout, HTTP 5xx)."""
    for answer in answers:
        if isinstance(answer, GitHubError) and (
            ends_run(answer) or (unanswered and isinstance(answer, GitHubUnanswered))
        ):
            raise answer


async def _ask[T](
    source: str,
    ask: Callable[[], Awaitable[list[T]]],
    denied: set[str],
    strict: bool,
) -> list[T] | None:
    """What ``ask`` reads; None when it failed. A source the App may not read
    (403) is added to ``denied`` and not asked for again: a refused request
    counts against GitHub's hourly limit."""
    if source in denied:
        return None
    answer = await _try(ask())
    if not isinstance(answer, GitHubError):
        return answer
    _raise_fatal(answer, unanswered=strict)
    if answer.status == HTTP_FORBIDDEN:
        denied.add(source)
    return None


async def read_required(
    client: GitHubClient,
    repo: str,
    base: str,
    *,
    denied: set[str] | None = None,
    strict: bool = False,
) -> Required:
    """The checks ``base`` requires, by its rulesets and its branch protection.
    ``strict``: an unanswered request is raised, not reported as unread.
    ``denied``: as ``_ask``; kept per repository, since GitHub refuses these for
    one repository (a plan without rulesets), not for the whole installation."""
    denied = set() if denied is None else denied
    answers = await asyncio.gather(
        _ask(f"rules:{repo}", lambda: client.ruleset_checks(repo, base), denied, strict),
        _ask(f"protection:{repo}", lambda: client.protection_checks(repo, base), denied, strict),
    )
    read = [answer for answer in answers if answer is not None]
    checks = dict.fromkeys(check for answer in read for check in answer)
    return Required(tuple(checks), complete=len(read) == len(answers))


async def read(
    client: GitHubClient,
    repo: str,
    number: int,
    head_sha: str,
    required: Required,
    *,
    denied: set[str] | None = None,
    strict: bool = False,
) -> CiReport:
    """The checks of ``head_sha``, the head of pull request ``number``.
    ``denied`` and ``strict``: as ``_ask`` and ``read_required``."""
    denied = set() if denied is None else denied
    runs, statuses = await asyncio.gather(
        _ask(CiSource.CHECK_RUNS, lambda: client.check_runs(repo, head_sha), denied, strict),
        _ask(CiSource.STATUSES, lambda: client.commit_statuses(repo, head_sha), denied, strict),
    )
    unread: set[CiSource] = set() if required.complete else {CiSource.REQUIRED}
    # Failed, or cut at the limit: there may be more.
    if runs is None or len(runs) >= MAX_CHECKS:
        unread.add(CiSource.CHECK_RUNS)
    if statuses is None or len(statuses) >= MAX_CHECKS:
        unread.add(CiSource.STATUSES)
    workflows: list[WorkflowRun] = []
    # Also with no name twice: a run triggered again may not have reported a job yet.
    if runs:
        workflows = (
            await _ask(_WORKFLOW_RUNS, lambda: client.workflow_runs(repo, head_sha), denied, strict)
            or []
        )
    page = client.pull_checks_url(repo, number)
    met: set[RequiredCheck] = set()

    def is_required(name: str, app_id: int | None) -> bool | None:
        matching = [
            r for r in required.checks if r.context == name and app_id in (None, r.app_id or app_id)
        ]
        met.update(matching)
        if matching:
            return True
        return False if required.complete else None

    checks = [
        _from_run(run, is_required(run.name, run.app_id), page)
        for run in _latest(runs or [], workflows)
    ]
    checks += [_from_status(s, is_required(s.context, None), page) for s in statuses or []]
    # A required check nothing has reported yet is one that has not finished,
    # unless the report may be among what was not read.
    if not unread & {CiSource.CHECK_RUNS, CiSource.STATUSES}:
        checks += [
            Check(_name(r.context), CheckState.QUEUED, True, page)
            for r in required.checks
            if r not in met
        ]
    checks.sort(key=lambda c: (not c.required, c.name.casefold()))
    return CiReport(tuple(checks), frozenset(unread))


type _Origin = tuple[int, str, str | None, tuple[int, ...]]


def _origin(run: WorkflowRun) -> _Origin | None:
    """What a newer run has to share with an older one to replace it: the
    workflow, the event, the branch and, for a pull request event, the pull
    request. None when that cannot be told (two pull requests with one head, or
    a fork's): another pull request's run must not hide a failure."""
    pulls: tuple[int, ...] = ()
    if run.event.startswith("pull_request"):
        if len(run.pulls) != 1:
            return None
        pulls = run.pulls
    return run.workflow_id, run.event, run.branch, pulls


def _replaced(runs: list[CheckRun], workflows: list[WorkflowRun]) -> set[int]:
    """The check suites a later run of the same origin replaced, whole: a job
    the later one has not reported yet counts as not run. Later is by what was
    executed, not by when the run was created: "Re-run" on an old run keeps its
    id and suite, and only its check runs are new."""
    last: dict[int, int] = {}
    for run in runs:
        if run.suite_id is not None:
            last[run.suite_id] = max(run.run_id, last.get(run.suite_id, run.run_id))
    newest: dict[_Origin, tuple[float, int, int]] = {}
    for workflow in workflows:
        origin = _origin(workflow)
        # One that ended without a job (cancelled while queued, refused at
        # startup) replaces nothing; one still going with none yet is the latest.
        if origin is None or (workflow.suite_id not in last and workflow.status == "completed"):
            continue
        rank = last.get(workflow.suite_id, math.inf), workflow.run_id, workflow.suite_id
        newest[origin] = max(rank, newest.get(origin, rank))
    return {
        w.suite_id
        for w in workflows
        if (origin := _origin(w)) in newest and w.suite_id != newest[origin][2]
    }


def _latest(runs: list[CheckRun], workflows: list[WorkflowRun]) -> list[CheckRun]:
    """``runs`` without the replaced ones. GitHub's ``filter=latest`` is per
    check suite, so a workflow triggered again on a commit still lists the old
    run. Where its workflow runs are known (``workflows``), see ``_replaced``. Of
    what is left, a cancelled run with a newer one of its name is left out; a
    failed one may be another workflow's job, so it stays."""
    replaced = _replaced(runs, workflows)
    kept = [run for run in runs if run.suite_id not in replaced]
    newest: dict[tuple[int | None, str], int] = {}
    for run in kept:
        key = run.app_id, run.name
        newest[key] = max(run.run_id, newest.get(key, run.run_id))
    # A concurrency group also cancels the run of another event (push, then
    # pull_request).
    return [
        run
        for run in kept
        if run.conclusion != "cancelled" or run.run_id == newest[run.app_id, run.name]
    ]


def unknown() -> CiReport:
    """Nothing could be read."""
    return CiReport((), frozenset(CiSource))


async def report(
    client: GitHubClient, repo: str, number: int, head_sha: str, base: str
) -> CiReport:
    """For a page view or a merge: never raises, what failed is unknown."""
    try:
        required = await read_required(client, repo, base)
        return await read(client, repo, number, head_sha, required)
    except GitHubError as exc:
        log.info("CI was not read: %s", exc.message)
        return unknown()


def _name(value: str) -> str:
    return visible_line(value)[:MAX_NAME_CHARS]


def _from_run(run: CheckRun, required: bool | None, page: str) -> Check:
    if run.status != "completed":
        state = CheckState.RUNNING if run.status == "in_progress" else CheckState.QUEUED
    elif run.conclusion in _PASSED:
        state = CheckState.PASSED
    elif run.conclusion == "skipped":
        state = CheckState.SKIPPED
    else:  # failure, cancelled, timed_out, action_required, stale, startup_failure
        state = CheckState.FAILED
    return Check(_name(run.name), state, required, run.url or page)


def _from_status(status: CommitStatus, required: bool | None, page: str) -> Check:
    state = {"success": CheckState.PASSED, "pending": CheckState.RUNNING}.get(
        status.state, CheckState.FAILED
    )
    return Check(_name(status.context), state, required, status.url or page)
