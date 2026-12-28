"""Reading the checks of a commit: check runs, commit statuses and which of
them the base branch requires (``domain.checks`` judges them).

Each of the three is a permission of its own, and an installation may not have
accepted it: what cannot be read is named in ``CiReport.unread``, never taken
for passed. Only an error no other request would survive (``ends_run``) is
raised.

All requests are conditional (``ETag``), so re-reading unchanged checks costs
none of GitHub's hourly limit.
"""

import asyncio
import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Final

from beacon.domain.checks import Check, CheckState, CiReport, CiSource
from beacon.github.client import (
    MAX_CHECKS,
    CheckRun,
    CommitStatus,
    GitHubClient,
    GitHubError,
    RequiredCheck,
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


async def _try[T](call: Awaitable[T]) -> T | GitHubError:
    try:
        return await call
    except GitHubError as exc:
        log.info("CI was not read: %s", exc.message)
        return exc


def _raise_if_ends_run(*answers: object) -> None:
    for answer in answers:
        if isinstance(answer, GitHubError) and ends_run(answer):
            raise answer


async def read_required(client: GitHubClient, repo: str, base: str) -> Required:
    """The checks ``base`` requires, by its rulesets and its branch protection."""
    rules, protection = await asyncio.gather(
        _try(client.ruleset_checks(repo, base)), _try(client.protection_checks(repo, base))
    )
    _raise_if_ends_run(rules, protection)
    read = [a for a in (rules, protection) if not isinstance(a, GitHubError)]
    checks = dict.fromkeys(check for answer in read for check in answer)
    return Required(tuple(checks), complete=len(read) == 2)


async def read(
    client: GitHubClient,
    repo: str,
    number: int,
    head_sha: str,
    required: Required,
) -> CiReport:
    """The checks of ``head_sha``, the head of pull request ``number``."""
    runs, statuses = await asyncio.gather(
        _try(client.check_runs(repo, head_sha)), _try(client.commit_statuses(repo, head_sha))
    )
    _raise_if_ends_run(runs, statuses)
    unread: set[CiSource] = set() if required.complete else {CiSource.REQUIRED}
    if isinstance(runs, GitHubError):
        unread.add(CiSource.CHECK_RUNS)
        runs = []
    elif len(runs) >= MAX_CHECKS:
        unread.add(CiSource.CHECK_RUNS)  # cut at the limit: there may be more
    if isinstance(statuses, GitHubError):
        unread.add(CiSource.STATUSES)
        statuses = []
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

    checks = [_from_run(run, is_required(run.name, run.app_id), page) for run in runs]
    checks += [_from_status(s, is_required(s.context, None), page) for s in statuses]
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
