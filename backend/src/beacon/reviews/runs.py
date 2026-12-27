"""Starting reviews, by the operator or by themselves, and sending them to a
machine (docs/github.md#a-run).

A **single** review is one run with the brief. A **full** one adds the same
reviewer and a second model, both without the brief: what a brief leads one
reviewer past, another finds.

A run goes to a connected machine whose agent takes ``review_pull``
(``BEACON_REVIEW_MACHINE`` pins one), through ``agents.dispatch`` like every
other action. No such machine, or none with room: the run waits.
"""

import logging
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.agents import dispatch, presence
from beacon.auth.principals import SYSTEM, Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.agents import AgentActionKind
from beacon.domain.reviews import UNKNOWN_REPO, Diff, PrState, RunBrief, RunStatus
from beacon.errors import Conflict, DomainError, ErrorCode, NotFound
from beacon.github import pulls
from beacon.models import (
    AgentConnection,
    GitHubRepo,
    Machine,
    Pull,
    PullBrief,
    ReviewFinding,
    ReviewRun,
)
from beacon.reviews import brief, findings, run_rows
from beacon.reviews.service import GITHUB_OFF, PULL_MERGED, check_human, check_known

log = logging.getLogger(__name__)

# How long a machine may review; its agent holds it to that.
MAX_MINUTES: Final = 30
# ... and how much later Beacon gives up on it: the agent downloads and unpacks
# first, and tries for a while to report (docs/agent.md#code-reviews).
MARGIN: Final = timedelta(minutes=20)
MAX_WAIT: Final = timedelta(hours=24)
# A machine without room is asked again after this long, or once a run ends there.
RETRY_AFTER: Final = timedelta(minutes=2)
# Automatic reviews: a pull request must have been quiet this long, and they
# stop while this many runs wait, so that a backlog starts a few at a time.
QUIET: Final = timedelta(minutes=5)
MAX_WAITING: Final = 3

# The page lists the newest runs; older ones stay in the database.
MAX_LISTED: Final = 20

PULL_CLOSED: Final = "the pull request is closed: reopen it on GitHub to have it reviewed"
RUN_OPEN: Final = "a review of this pull request is already waiting or running"
NO_MACHINE: Final = (
    "no machine may run reviews: switch the agent of one on (Machines), "
    "with reviews = true in its config"
)
WAITS_FOR_BRIEF: Final = "the brief is being written"
WAITS_FOR_ANY: Final = "no connected machine runs reviews"
WAITS_FOR_ITS_TURN: Final = "it is about to be sent to a machine"
WAITS_FOR_ROOM: Final = "every machine that runs reviews is busy"


class ReviewKind(StrEnum):
    SINGLE = "single"
    FULL = "full"


async def start(
    db: AsyncSession, actor: Principal, pull_id: str, kind: ReviewKind, *, settings: Settings
) -> list[ReviewRun]:
    """Queue the runs of a review of the pull request's head (the caller commits).

    Raises:
        Conflict: GitHub or the agents are off, the pull request is not open or in
            a repository Beacon does not know, or a review of it is open.
        NotFound: no such pull request.
    """
    check_human(actor)
    if not settings.github_enabled:
        raise Conflict(GITHUB_OFF, code="github_off")
    # The row's lock makes "is one open? then add one" a single step.
    pull = await db.get(Pull, pull_id, with_for_update=True, populate_existing=True)
    if pull is None:
        raise NotFound(f"no pull request {pull_id!r}")
    check_known(pull)
    open_run = await db.scalar(select(exists().where(ReviewRun.pull_id == pull_id, run_rows.OPEN)))
    refused = await refusal(db, settings, PrState(pull.state), is_open=bool(open_run))
    if refused is not None:
        raise Conflict(refused[0], code=refused[1])
    return await _queue(db, actor, pull, kind, settings=settings)


async def refusal(
    db: AsyncSession, settings: Settings, state: PrState, *, is_open: bool
) -> tuple[str, ErrorCode] | None:
    """Why a review cannot be started on a pull request now, in the words
    ``start`` refuses with; None when it can."""
    if not settings.agent_enabled:
        return dispatch.AGENTS_OFF, "agents_off"
    may_run = select(exists().where(*_may_run(settings)))
    if not await db.scalar(may_run):
        return NO_MACHINE, "agents_off"
    if state is PrState.MERGED:
        return PULL_MERGED, "pull_request_merged"
    if state is PrState.CLOSED:
        return PULL_CLOSED, "pull_request_closed"
    return (RUN_OPEN, "run_open") if is_open else None


async def _queue(
    db: AsyncSession, actor: Principal, pull: Pull, kind: ReviewKind, *, settings: Settings
) -> list[ReviewRun]:
    reviewers = [(settings.review_model, await brief.request(db, settings, pull))]
    if kind is ReviewKind.FULL:
        reviewers += [
            (settings.review_model, RunBrief.WITHOUT),
            (settings.review_second_model, RunBrief.WITHOUT),
        ]
    now = utcnow()
    runs = [
        ReviewRun(
            run_id=str(uuid.uuid4()),
            pull_id=pull.pull_id,
            commit_sha=pull.head_sha,
            base_branch=pull.base_branch,
            model=model,
            brief=with_brief.value,
            status=RunStatus.QUEUED.value,
            # Told apart, so that they are listed in this order.
            created_at=now + timedelta(microseconds=position),
        )
        for position, (model, with_brief) in enumerate(reviewers)
    ]
    db.add_all(runs)
    await db.flush()
    audit.record(
        db,
        actor,
        "review.start",
        target=pull.pull_id,
        payload={
            "runs": [run.run_id for run in runs],
            "commit": pull.head_sha,
            "base": pull.base_branch,
        },
        detail=audit.detail(kind=kind.value, pr=pull.number, reviews=len(runs)),
    )
    await pulls.announce(db, [pull.pull_id])
    await run_rows.dispatch_soon(db)
    return runs


# --- by themselves ------------------------------------------------------------------------


async def start_due(db: AsyncSession, settings: Settings, now: datetime) -> None:
    """Queue a single review of the pull requests whose present changes nobody
    has reviewed, newest first; commits after each. Never one from a fork, whose
    code and description anyone may write, and one attempt per head commit and
    base branch, whatever came of it."""
    waiting = await db.scalar(
        select(func.count())
        .select_from(ReviewRun)
        .where(ReviewRun.status == RunStatus.QUEUED.value)
    )
    room = MAX_WAITING - (waiting or 0)
    if room <= 0 or await refusal(db, settings, PrState.OPEN, is_open=False) is not None:
        return
    seen = exists().where(
        ReviewRun.pull_id == Pull.pull_id,
        ReviewRun.commit_sha == Pull.head_sha,
        ReviewRun.base_branch == Pull.base_branch,
    )
    due = (
        Pull.state == PrState.OPEN.value,
        Pull.draft.is_(False),
        Pull.from_fork.is_(False),
        Pull.repo.not_like(f"{UNKNOWN_REPO}%"),
        # Anything that happens to a pull request, a push above all, moves this.
        Pull.updated_at <= now - QUIET,
        ~seen,
        ~exists().where(ReviewRun.pull_id == Pull.pull_id, run_rows.OPEN),
    )
    found = await db.scalars(
        select(Pull.pull_id)
        .join(GitHubRepo, GitHubRepo.repo == Pull.repo)
        .where(*due, GitHubRepo.installed)
        .order_by(Pull.updated_at.desc(), Pull.pull_id)
        .limit(room)
    )
    for pull_id in found.all():
        # Again, with the row locked: the operator may have started one meanwhile.
        pull = await db.scalar(
            select(Pull)
            .where(Pull.pull_id == pull_id, *due)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if pull is not None:
            await _queue(db, SYSTEM, pull, ReviewKind.SINGLE, settings=settings)
        await db.commit()


# --- to a machine -------------------------------------------------------------------------


def _may_run(settings: Settings) -> list[ColumnElement[bool]]:
    allowed: list[ColumnElement[bool]] = [
        Machine.revoked_at.is_(None),
        Machine.agent_enabled.is_(True),
    ]
    if settings.review_machine is not None:
        allowed.append(Machine.name == settings.review_machine)
    return allowed


async def _reviewers(db: AsyncSession, settings: Settings, now: datetime) -> list[str]:
    """The machines that are connected and run reviews, the least busy first."""
    if not settings.agent_enabled:
        return []
    busy = (
        select(func.count())
        .where(
            ReviewRun.machine_id == Machine.machine_id, ReviewRun.status == RunStatus.RUNNING.value
        )
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Machine.machine_id, AgentConnection)
        .join(AgentConnection, AgentConnection.machine_id == Machine.machine_id)
        .where(*_may_run(settings))
        .order_by(busy, Machine.name)
        .execution_options(populate_existing=True)
    )
    return [
        machine_id
        for machine_id, conn in rows
        if presence.is_online(conn, now) and conn.capabilities.get("review_pull")
    ]


async def send_queued(db: AsyncSession, settings: Settings, now: datetime) -> None:
    """Send the queued runs to machines; commits after each."""
    for run_id in await run_rows.next_queued(db, now - RETRY_AFTER):
        machines = await _reviewers(db, settings, now)
        if not machines:
            return
        await _send(db, settings, run_id, machines)
        await db.commit()


async def _send(
    db: AsyncSession, settings: Settings, run_id: str, machines: Collection[str]
) -> None:
    run = await run_rows.locked(db, run_id)
    if run is None or run.status != RunStatus.QUEUED.value:
        return
    # Another one than the one that had no room, if there is another.
    machine_id = min(machines, key=lambda candidate: candidate == run.machine_id)
    try:
        action = await dispatch.dispatch(
            db,
            machine_id,
            AgentActionKind.REVIEW_PULL,
            {"run_id": run.run_id, "model": run.model, "max_minutes": MAX_MINUTES},
            actor=SYSTEM,
            settings=settings,
        )
    except DomainError as exc:
        # Gone or switched off this moment: the next round finds another.
        log.info("review run %s was not sent: %s", run_id, exc.message)
        return
    run.status = RunStatus.RUNNING.value
    run.machine_id = machine_id
    run.action_id = action.action_id
    run.refused_at = None
    run.deadline_at = utcnow() + timedelta(minutes=MAX_MINUTES) + MARGIN
    await pulls.announce(db, [run.pull_id])


async def missing_machine(db: AsyncSession, settings: Settings) -> str | None:
    """Why no machine can take a run now, for the operator; None when one is
    connected (it may still have no room)."""
    if not settings.agent_enabled:
        return dispatch.AGENTS_OFF
    if await _reviewers(db, settings, utcnow()):
        return None
    if settings.review_machine is not None:
        return f"{settings.review_machine} is not connected, or does not run reviews"
    return WAITS_FOR_ANY


def waits_for(run: ReviewRun, missing: str | None) -> str | None:
    """What ``run`` waits for; ``missing`` is ``missing_machine``'s answer."""
    if run.status != RunStatus.QUEUED.value:
        return None
    if run.brief == RunBrief.WAITING.value:
        return WAITS_FOR_BRIEF
    if missing is not None:
        return missing
    return WAITS_FOR_ITS_TURN if run.refused_at is None else WAITS_FOR_ROOM


# --- as shown ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reviews:
    """What Beacon holds of a pull request's reviews, for its page."""

    # Newest first, each with the name of the machine it was sent to, and
    # whether it is ``run_rows.replaced``.
    runs: list[tuple[ReviewRun, str | None, bool]]
    # Of the newest changes with a finished review: the present ones, when they
    # have one.
    findings: list[ReviewFinding]
    findings_outdated: bool
    # The brief of the present changes; None: nobody asked for one.
    brief: PullBrief | None
    # Why no machine can take a run now.
    missing_machine: str | None
    # Why a review cannot be started now.
    refusal: str | None


async def reviews_of(db: AsyncSession, settings: Settings, pull: Pull, now: Diff) -> Reviews:
    """The reviews of ``pull``, judged against the changes shown (``now``)."""
    rows = await db.execute(
        select(ReviewRun, Machine.name, run_rows.replaced())
        .outerjoin(Machine, Machine.machine_id == ReviewRun.machine_id)
        .where(ReviewRun.pull_id == pull.pull_id)
        .order_by(ReviewRun.created_at.desc(), ReviewRun.run_id.desc())
        .limit(MAX_LISTED)
        .execution_options(populate_existing=True)
    )
    found: list[tuple[ReviewRun, str | None, bool]] = [
        (run, machine, replaced) for run, machine, replaced in rows
    ]
    is_open = any(run.status in (RunStatus.QUEUED, RunStatus.RUNNING) for run, *_ in found)
    refused = await refusal(db, settings, PrState(pull.state), is_open=is_open)
    row = (
        await db.execute(
            select(ReviewRun.commit_sha, ReviewRun.base_branch)
            .where(
                ReviewRun.pull_id == pull.pull_id,
                ReviewRun.status == RunStatus.DONE.value,
                ReviewRun.brief.is_not(None),
            )
            .order_by(run_rows.over(now).desc(), ReviewRun.created_at.desc())
            .limit(1)
        )
    ).one_or_none()
    read = None if row is None else Diff(*row)
    return Reviews(
        runs=found,
        findings=[] if read is None else await findings.of_diff(db, pull.pull_id, read),
        findings_outdated=read is not None and read != now,
        brief=await db.get(
            PullBrief, (pull.pull_id, now.head_sha, now.base_branch), populate_existing=True
        ),
        missing_machine=await missing_machine(db, settings),
        refusal=None if refused is None else refused[0],
    )
