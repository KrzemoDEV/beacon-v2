"""The row of a run and how it moves (docs/github.md#a-run).

``queued`` (waiting for its brief or for a machine) -> ``running`` (sent to a
machine) -> ``done`` or ``failed``. A machine that has no room, or never
answered, puts it back to ``queued``. Every move is made here, with the row
locked, and announced to open panels; a run that is over never moves again.

Once a machine has fetched the bundle (``started_at``) only its report, a push
or the deadline ends the run. The answer on the agent's socket says no more
than that the review was started.

Nothing here commits.
"""

from datetime import datetime
from typing import Final

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from beacon.clock import utcnow
from beacon.domain.agents import AgentActionKind, AgentActionState
from beacon.domain.reviews import Diff, FindingState, PrState, RunBrief, RunStatus, Severity
from beacon.github import pulls
from beacon.ingest.redaction import cut
from beacon.models import AgentAction, Machine, Pull, ReviewFinding, ReviewRun
from beacon.worker.jobs import enqueue
from beacon.worker.registry import run_now

# The jobs (``reviews/jobs.py``) that send queued runs out and trace ended ones.
RUNS_JOB: Final = "review_runs"
TRACE_JOB: Final = "review_run_trace"

HEAD_MOVED: Final = "new commits were pushed while it was reviewed; review the new ones"
BASE_MOVED: Final = (
    "the pull request was sent to another base branch while it was reviewed; review it again"
)
MAX_ERROR_CHARS: Final = 1_000
# The agent's refusals that say "not now"; any other says "not here".
NOT_NOW: Final = frozenset({"busy", "limit_reached", "expired"})

OPEN: Final = ReviewRun.status.in_([RunStatus.QUEUED.value, RunStatus.RUNNING.value])


def over(diff: Diff) -> ColumnElement[bool]:
    """The runs over ``diff``."""
    return and_(ReviewRun.commit_sha == diff.head_sha, ReviewRun.base_branch == diff.base_branch)


async def last_read(db: AsyncSession, pull_id: str, now: Diff) -> Diff | None:
    """The changes whose findings count: the present ones (``now``) when a review
    of them finished, else those of the newest finished review; None: there is
    none."""
    row = (
        await db.execute(
            select(ReviewRun.commit_sha, ReviewRun.base_branch)
            .where(
                ReviewRun.pull_id == pull_id,
                ReviewRun.status == RunStatus.DONE.value,
                ReviewRun.brief.is_not(None),
            )
            .order_by(over(now).desc(), ReviewRun.created_at.desc())
            .limit(1)
        )
    ).one_or_none()
    return None if row is None else Diff(*row)


def replaced() -> ColumnElement[bool]:
    """A failed run that no longer counts: the same reviewer (its model, and
    whether it was to have the brief) finished a later run over the same diff.
    Another reviewer's success does not stand in for it."""
    later = aliased(ReviewRun)
    return and_(
        ReviewRun.status == RunStatus.FAILED.value,
        exists().where(
            later.pull_id == ReviewRun.pull_id,
            later.commit_sha == ReviewRun.commit_sha,
            later.base_branch == ReviewRun.base_branch,
            later.model == ReviewRun.model,
            # One whose brief was not written is still the reviewer that gets it.
            (later.brief == RunBrief.WITHOUT.value) == (ReviewRun.brief == RunBrief.WITHOUT.value),
            later.status == RunStatus.DONE.value,
            later.created_at > ReviewRun.created_at,
        ),
    )


def moved(read: Diff, now: Diff) -> str | None:
    """Why a run over ``read`` is about changes that are gone; None while the
    pull request is still at them."""
    if read.head_sha != now.head_sha:
        return HEAD_MOVED
    return None if read == now else BASE_MOVED


async def locked(db: AsyncSession, run_id: str) -> ReviewRun | None:
    return await db.get(ReviewRun, run_id, with_for_update=True, populate_existing=True)


async def dispatch_soon(db: AsyncSession) -> None:
    """Have the worker look at the queued runs now, not at its next round."""
    await run_now(db, RUNS_JOB, now=utcnow())


async def end(db: AsyncSession, run: ReviewRun, status: RunStatus, error: str | None) -> None:
    """The open ``run`` (locked) is over, and its machine may take another."""
    run.status = status.value
    run.error = None if error is None else cut(error, MAX_ERROR_CHARS)
    run.finished_at = utcnow()
    await enqueue(db, TRACE_JOB, {"run_id": run.run_id})
    await pulls.announce(db, [run.pull_id])
    await dispatch_soon(db)


async def fail(db: AsyncSession, run: ReviewRun, error: str) -> None:
    await end(db, run, RunStatus.FAILED, error)


async def on_action_final(db: AsyncSession, action: AgentAction) -> None:
    """``action`` just became final: when it is a review the machine did not
    take, its run waits again, or fails if no waiting will help."""
    if (
        action.kind != AgentActionKind.REVIEW_PULL.value
        or action.state == AgentActionState.SUCCEEDED.value
    ):
        return
    run = await db.scalar(
        select(ReviewRun)
        .where(
            ReviewRun.action_id == action.action_id,
            ReviewRun.status == RunStatus.RUNNING.value,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    # Fetched already: the machine works on it, whatever became of its answer.
    if run is None or run.started_at is not None:
        return
    if action.error_code in NOT_NOW:
        run.status = RunStatus.QUEUED.value
        run.action_id = None
        run.deadline_at = None
        run.refused_at = utcnow()
        await pulls.announce(db, [run.pull_id])
        return
    machine = await db.get(Machine, action.machine_id)
    name = "the machine" if machine is None else machine.name
    await fail(db, run, f"{name} did not take the review: {action.error_message}")


async def fail_moved(db: AsyncSession) -> None:
    """Fail the open runs over changes that are no longer the pull request's,
    and those still waiting for one that is no longer open: nobody needs them."""
    rows = await db.execute(
        select(ReviewRun, Pull)
        .join(Pull, Pull.pull_id == ReviewRun.pull_id)
        .where(
            OPEN,
            or_(
                Pull.head_sha != ReviewRun.commit_sha,
                Pull.base_branch != ReviewRun.base_branch,
                and_(
                    ReviewRun.status == RunStatus.QUEUED.value,
                    Pull.state != PrState.OPEN.value,
                ),
            ),
        )
        .with_for_update(of=ReviewRun, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    for run, pull in rows.all():
        await fail(
            db,
            run,
            moved(run.diff, pull.diff)
            or f"the pull request was {pull.state} before a machine took the review",
        )


async def fail_overdue(db: AsyncSession, now: datetime, waited_since: datetime) -> None:
    """Fail the runs whose machine did not report by their deadline, and those
    that wait since before ``waited_since``."""
    rows = await db.execute(
        select(ReviewRun, Machine.name)
        .outerjoin(Machine, Machine.machine_id == ReviewRun.machine_id)
        .where(
            or_(
                (ReviewRun.status == RunStatus.RUNNING.value) & (ReviewRun.deadline_at <= now),
                (ReviewRun.status == RunStatus.QUEUED.value)
                & (ReviewRun.created_at <= waited_since),
            )
        )
        .with_for_update(of=ReviewRun, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    for run, machine in rows.all():
        if run.status == RunStatus.RUNNING.value:
            await fail(db, run, f"{machine or 'the machine'} never reported a result")
        else:
            await fail(db, run, "no machine took it within 24 hours")


async def next_queued(db: AsyncSession, retry_before: datetime) -> list[str]:
    """The queued runs to send out now, oldest first: not waiting for a brief,
    and not just refused, unless a run has ended on that machine since."""
    ended = aliased(ReviewRun)
    ids = await db.scalars(
        select(ReviewRun.run_id)
        .where(
            ReviewRun.status == RunStatus.QUEUED.value,
            ReviewRun.brief != RunBrief.WAITING.value,
            or_(
                ReviewRun.refused_at.is_(None),
                ReviewRun.refused_at <= retry_before,
                exists().where(
                    ended.machine_id == ReviewRun.machine_id,
                    ended.finished_at > ReviewRun.refused_at,
                ),
            ),
        )
        .order_by(ReviewRun.created_at, ReviewRun.run_id)
    )
    return list(ids)


async def open_high(db: AsyncSession, pull_id: str, diff: Diff) -> int:
    """How many high findings of finished reviews of ``diff`` are still open:
    with any, the pull request is neither approved nor merged."""
    count = await db.scalar(
        select(func.count())
        .select_from(ReviewFinding)
        .join(ReviewRun, ReviewRun.run_id == ReviewFinding.run_id)
        .where(
            ReviewRun.pull_id == pull_id,
            over(diff),
            ReviewRun.status == RunStatus.DONE.value,
            ReviewFinding.severity == Severity.HIGH.value,
            ReviewFinding.state == FindingState.OPEN.value,
        )
    )
    return count or 0
