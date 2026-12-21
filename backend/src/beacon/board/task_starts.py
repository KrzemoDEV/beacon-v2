"""Task starts: a new session started on a machine for one queued task.

The Assign dialog's "New session" (``POST /api/tasks/{id}/start-session``,
``agents/start.py``) sends ``start_session`` with a session id Beacon chose,
and records it here (``TaskStart``). The task stays queued meanwhile; the
partial unique index allows one open start per task.

**Link.** The session's first ingested event (``api/events.py``, before the
hook's answer is composed) finds its open start by session id and leases the
task to it with ``leases.assign_task``, as the person who asked. The brief is
then queued, and the same SessionStart's answer carries it. Whether the
agent's result comes before or after that event does not matter: only the
event links, and only an open start, so a repeated event links nothing twice.

**Failure.** A start fails (``failed_at``, ``outcome``) when:

* the agent refuses or fails the action, or it expires (``on_action_final``,
  from ``dispatch``): ``start_failed``;
* the session has not reported ``task_start_timeout_seconds`` after the start
  (its folder's repository is no longer the project's, or it died at once):
  the periodic ``task_start_sweep``, ``no_session``;
* the task can no longer be leased to the session when its first event
  comes (someone assigned it meanwhile, it was cancelled):
  ``task_taken``. The session keeps running: it is the operator's to use.

The task itself never changes on a failure: it is still queued.
"""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import SYSTEM, Principal, PrincipalKind
from beacon.board import leases
from beacon.board import tasks as board_tasks
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.agents import AgentActionKind, AgentActionState
from beacon.domain.tasks import TaskStartOutcome
from beacon.errors import Conflict, DomainError
from beacon.ids import new_id
from beacon.models import AgentAction, Task, TaskStart
from beacon.worker.registry import JobContext, periodic

# Per sweep run; the rest waits for the next one.
BATCH = 200


# The agent's ``limit_reached`` message, which carries two numbers and nothing else.
LIMIT_REACHED = re.compile(r"(\d{1,4}) sessions are running; this machine allows (\d{1,4})")


def start_failure(row: AgentAction) -> str:
    """Beacon's sentence for a start the agent refused or failed: the error code and, for a
    full machine, its two numbers, rebuilt from the agent's message. The rest of the
    agent's message is its own text and is never copied."""
    code = row.error_code or row.state
    reason = f"the agent did not start the session ({code})"
    if code == "limit_reached":
        found = LIMIT_REACHED.fullmatch(row.error_message or "")
        if found is not None:
            reason += f": {found[1]} sessions are running; this machine allows {found[2]}"
    return reason


# Neither linked nor failed yet.
OPEN = and_(TaskStart.linked_at.is_(None), TaskStart.failed_at.is_(None))


async def open_start(db: AsyncSession, task_id: str) -> TaskStart | None:
    return await db.scalar(select(TaskStart).where(TaskStart.task_id == task_id, OPEN))


async def open_starts(db: AsyncSession, task_ids: Sequence[str]) -> dict[str, TaskStart]:
    """task_id -> its open start, for the tasks that have one (one query)."""
    if not task_ids:
        return {}
    rows = await db.scalars(select(TaskStart).where(TaskStart.task_id.in_(task_ids), OPEN))
    return {row.task_id: row for row in rows}


async def latest_start(db: AsyncSession, task_id: str) -> TaskStart | None:
    return await db.scalar(
        select(TaskStart)
        .where(TaskStart.task_id == task_id)
        .order_by(TaskStart.created_at.desc())
        .limit(1)
    )


async def record(
    db: AsyncSession,
    actor: Principal,
    *,
    task_id: str,
    action: AgentAction,
    session_id: str,
    machine: str,
    tool: str,
    knowledge: str | None,
) -> TaskStart:
    """Remember a start just dispatched (the caller commits). Conflict when
    the task has an open start already (two clicks racing)."""
    row = TaskStart(
        start_id=new_id(),
        task_id=task_id,
        action_id=action.action_id,
        session_id=session_id,
        machine=machine,
        tool=tool,
        knowledge=knowledge,
        created_by_kind=actor.kind,
        created_by_id=actor.id,
        created_at=action.created_at,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        raise Conflict("a session is already being started for this task") from None
    audit.record(
        db,
        actor,
        "task.start_session",
        target=task_id,
        payload={"session_id": session_id, "machine": machine, "action_id": action.action_id},
        detail=audit.detail(machine=machine, tool=tool, session=session_id),
    )
    return row


async def link(db: AsyncSession, settings: Settings, session_id: str) -> None:
    """The session's event is in: lease the task of its open start to it,
    if it has one (the caller commits, with the event). Idempotent."""
    start = await db.scalar(
        select(TaskStart).where(TaskStart.session_id == session_id, OPEN).with_for_update()
    )
    if start is None:
        return
    # The person who asked: assigning is theirs (and a stale check is
    # theirs to skip, as on the Assign button).
    actor = Principal(kind=cast(PrincipalKind, start.created_by_kind), id=start.created_by_id)
    now = utcnow()
    try:
        async with db.begin_nested():
            await leases.assign_task(
                db, actor, start.task_id, session_id, settings=settings, knowledge=start.knowledge
            )
    except DomainError as exc:
        await _fail(db, start, TaskStartOutcome.TASK_TAKEN, exc.message, now)
        return
    start.linked_at = now
    start.outcome = TaskStartOutcome.LINKED.value


async def on_action_final(db: AsyncSession, row: AgentAction) -> None:
    """``row`` (a ``start_session``) just became final: a start it belongs
    to fails unless the agent started the session (the caller commits)."""
    if row.kind != AgentActionKind.START_SESSION.value:
        return
    start = await db.scalar(
        select(TaskStart).where(TaskStart.action_id == row.action_id).with_for_update()
    )
    if start is None:
        return
    if row.state == AgentActionState.SUCCEEDED.value:
        sent = (row.result or {}).get("prompt_sent")
        if isinstance(sent, bool):
            start.prompt_sent = sent
        if sent is False:
            audit.record(
                db,
                SYSTEM,
                "task.start_prompt_unsent",
                target=start.task_id,
                payload={"session_id": start.session_id},
                outcome="error",
                detail=audit.detail(
                    "a dialog was open in the new terminal: the kickoff prompt was not typed",
                    session=start.session_id,
                ),
            )
        return
    if start.linked_at is not None or start.failed_at is not None:
        return
    await _fail(db, start, TaskStartOutcome.START_FAILED, start_failure(row), utcnow())


async def fail_overdue(db: AsyncSession, now: datetime, *, settings: Settings) -> int:
    """Fail every open start whose session has not reported within
    ``task_start_timeout_seconds`` (the caller commits)."""
    due = now - timedelta(seconds=settings.task_start_timeout_seconds)
    rows = await db.scalars(
        select(TaskStart)
        .where(OPEN, TaskStart.created_at <= due)
        .order_by(TaskStart.created_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    )
    count = 0
    for start in list(rows):
        await _fail(
            db,
            start,
            TaskStartOutcome.NO_SESSION,
            "the new session never reported to Beacon",
            now,
        )
        count += 1
    return count


async def _fail(
    db: AsyncSession, start: TaskStart, outcome: TaskStartOutcome, reason: str, now: datetime
) -> None:
    start.failed_at = now
    start.outcome = outcome.value
    start.error = reason
    audit.record(
        db,
        SYSTEM,
        "task.start_failed",
        target=start.task_id,
        payload={"session_id": start.session_id, "outcome": outcome.value},
        outcome="error",
        # ``reason`` is Beacon's own sentence (a refusal of the board's
        # checks, or one written above), never the agent's text.
        detail=audit.detail(reason, outcome=outcome.value, session=start.session_id),
    )
    task = await db.get(Task, start.task_id)
    if task is not None:
        await board_tasks.announce(db, task)


def _sweep_interval(settings: Settings) -> float:
    return settings.lease_sweep_interval_seconds


@periodic("task_start_sweep", every=_sweep_interval, timeout=30)
async def task_start_sweep(ctx: JobContext) -> None:
    await fail_overdue(ctx.db, ctx.now, settings=ctx.settings)
