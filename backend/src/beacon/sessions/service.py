"""Session summaries and the session writes shared by the panel route and the
chat's ``ack_session`` action, so both acknowledge an alert by exactly the
same rule and every list, frame and answer builds summaries the same way.
Archiving is shared the same way by the panel route and the archive sweep."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, project_counts
from beacon.agents import dispatch as agent_dispatch
from beacon.agents import presence
from beacon.agents.linking import started_by_beacon
from beacon.auth.principals import Principal
from beacon.board import leases
from beacon.board import tasks as board_tasks
from beacon.board.messages import reply_blocked
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.agents import AgentActionKind
from beacon.domain.status import (
    ALERT_STATUSES,
    END_HOOK,
    REMINDER_HOOK,
    REMINDER_TOOL,
    WAITING_LOOKBACK,
    SessionStatus,
    WaitingFor,
    waiting_for,
)
from beacon.domain.tasks import AssignmentOutcome, TaskStatus
from beacon.errors import Conflict, Invalid, NotFound
from beacon.ingest.event import MAX_CLOCK_SKEW
from beacon.models import AgentSession, Assignment, Event, Machine
from beacon.realtime.bus import notify
from beacon.sessions.views import KillOutcome, SessionSummary

# The tmux panes kill_session takes (TMUX_PANE: "%" and a number); anything
# else the reporter sent is not sent on.
TMUX_PANE = re.compile(r"%[0-9]{1,9}")

# How long the agent lets a closed session leave on its own (``/exit``) before it kills
# its tmux session or process: closing frees the machine's slot, so it does not wait long.
CLOSE_GRACE_S = 3


async def _waiting_for(
    db: AsyncSession, rows: Sequence[AgentSession]
) -> dict[str, WaitingFor | None]:
    """What each waiting session in ``rows`` waits for, from its newest events, in one query
    however many wait (a lateral join takes each session's newest events from its index)."""
    waiting = {row.session_id: row.status for row in rows if row.status is SessionStatus.WAITING}
    if not waiting:
        return {}
    newest = (
        select(Event.hook_event_name, Event.received_at, Event.event_id)
        .where(Event.session_id == AgentSession.session_id)
        .order_by(Event.received_at.desc(), Event.event_id.desc())
        .limit(WAITING_LOOKBACK)
        .lateral()
    )
    found = await db.execute(
        select(AgentSession.session_id, newest.c.hook_event_name)
        .join(newest, true())
        .where(AgentSession.session_id.in_(waiting))
        .order_by(AgentSession.session_id, newest.c.received_at.desc(), newest.c.event_id.desc())
    )
    hooks: dict[str, list[str | None]] = {session_id: [] for session_id in waiting}
    for session_id, hook in found:
        hooks[session_id].append(hook)
    return {
        session_id: waiting_for(status, hooks[session_id]) for session_id, status in waiting.items()
    }


async def summarize(
    db: AsyncSession,
    rows: Sequence[AgentSession],
    settings: Settings,
    *,
    full_message: bool = False,
) -> list[SessionSummary]:
    """``rows`` as summaries, the one way every list, frame and answer builds them: each session is
    judged by its own project's threshold, and its links and what it waits for are loaded for all
    the rows at once (never one query per row)."""
    linked = await started_by_beacon(db, [row.session_id for row in rows])
    thresholds = await project_counts.stale_thresholds(
        db, [row.project_id for row in rows], settings.stale_after
    )
    waiting = await _waiting_for(db, rows)
    now = utcnow()
    return [
        SessionSummary.build(
            row,
            now,
            thresholds.for_project(row.project_id),
            started_by_beacon=row.session_id in linked,
            waiting_for=waiting.get(row.session_id),
            reply_blocked=reply_blocked(row.tool, settings),
            full_message=full_message,
        )
        for row in rows
    ]


async def announce(db: AsyncSession, row: AgentSession, settings: Settings) -> None:
    """Tell open panels about this session once the transaction commits."""
    [summary] = await summarize(db, [row], settings)
    await notify(db, "session", {"session": summary.model_dump(mode="json")}, ref=row.session_id)


async def acknowledge_session(
    db: AsyncSession, session_id: str, seen_event_received_at: datetime, settings: Settings
) -> AgentSession:
    """Silence this session's alert until an event newer than
    ``seen_event_received_at`` (the one the human saw). Idempotent; the
    caller commits."""
    # Locked: an event stored between this read and the write would be missed below.
    row = await db.get(
        AgentSession, session_id, with_for_update={"key_share": True}, populate_existing=True
    )
    if row is None:
        raise NotFound("unknown session")
    now = utcnow()
    # Never in the future (that would silence events not yet received), and
    # never moving an earlier acknowledgement backwards.
    acked_at = min(seen_event_received_at, now)
    if acked_at < row.last_event_received_at and await _nothing_new_since(db, row, acked_at):
        acked_at = row.last_event_received_at
    if row.acked_at is None or row.acked_at < acked_at:
        row.acked_at = acked_at
    await db.flush()
    await announce(db, row, settings)
    return row


async def _nothing_new_since(db: AsyncSession, row: AgentSession, seen: datetime) -> bool:
    """True when all that came after ``seen`` is Claude Code's reminder or the session's end: the
    alert the human saw is still the newest thing the session said. The same rule as ingest's,
    for an ack that arrives after them."""
    if row.status not in (SessionStatus.READY, SessionStatus.DONE):
        return False
    hook = func.coalesce(Event.hook_event_name, "")
    says_nothing = or_(hook == END_HOOK, and_(hook == REMINDER_HOOK, Event.tool == REMINDER_TOOL))
    newest = (
        await db.execute(
            select(Event.status, Event.received_at)
            .where(Event.session_id == row.session_id, not_(says_nothing))
            # The order ingest applies events in: a late, older event does not count as newer.
            .order_by(
                func.least(Event.event_at, Event.received_at + MAX_CLOCK_SKEW).desc(),
                Event.received_at.desc(),
            )
            .limit(1)
        )
    ).first()
    return newest is not None and newest.status in ALERT_STATUSES and newest.received_at <= seen


@dataclass(slots=True)
class Archived:
    row: AgentSession
    # What became of the session on its machine; None when it was archived already.
    kill: KillOutcome | None
    # The agent action that stops or kills it, when one was sent.
    action_id: str | None


@dataclass(slots=True)
class Closed:
    row: AgentSession
    kill: KillOutcome
    action_id: str | None


async def _release_leases(
    db: AsyncSession, actor: Principal, session_id: str, now: datetime, settings: Settings
) -> list[str]:
    """Give the tasks the session holds back to the queue (or fail them when their
    attempts are used up), like the lease sweep does for a session that ended."""
    task_ids = list(
        await db.scalars(
            select(Assignment.task_id).where(
                Assignment.session_id == session_id, Assignment.released_at.is_(None)
            )
        )
    )
    released = []
    for task_id in task_ids:
        task = await board_tasks.lock_task(db, task_id)
        # Not told: an archived session is going away, or gone already.
        ended = await leases.end_attempt(
            db, actor, task, AssignmentOutcome.SESSION_ENDED, tell_session=False, settings=settings
        )
        if ended is None:
            continue
        task.status = TaskStatus.FAILED if task.attempts >= task.max_attempts else TaskStatus.QUEUED
        task.updated_at = now
        await db.flush()
        audit.record(
            db,
            actor,
            "task.release",
            target=task_id,
            payload={"outcome": AssignmentOutcome.SESSION_ENDED.value, "status": task.status.value},
            detail=audit.detail("session archived", status=task.status.value),
        )
        await board_tasks.announce(db, task)
        released.append(task_id)
    return released


async def _kill_params(
    db: AsyncSession, row: AgentSession, machine: Machine, now: datetime, *, kill_unmanaged: bool
) -> tuple[AgentActionKind, dict[str, Any]] | KillOutcome:
    """The action that ends the session on its machine: ``stop_session`` for one Beacon
    started (the agent knows it), ``kill_session`` by tmux pane or pid for one a human
    started, if the agent can and ``kill_unmanaged``; otherwise why nothing is sent."""
    if row.session_id in await started_by_beacon(db, [row.session_id]):
        return AgentActionKind.STOP_SESSION, {"session_id": row.session_id}
    if not kill_unmanaged:
        return "skipped"
    conn = await presence.online_connection(db, machine.machine_id, now)
    if conn is None:
        return "agent_offline"
    if not (conn.capabilities or {}).get("kill_session"):
        return "unsupported"
    target: dict[str, Any] = {}
    if row.tmux_target is not None and TMUX_PANE.fullmatch(row.tmux_target):
        target["tmux_target"] = row.tmux_target
    if row.pid is not None:
        target["pid"] = row.pid
    if not target:
        # Neither a pane nor a process to aim at (an older reporter).
        return "unsupported"
    params = {
        "session_id": row.session_id,
        **target,
        # The session's process was running when its last event came: one started later is
        # another session that reuses the pid or the pane.
        "started_before": row.last_event_received_at.isoformat(),
    }
    return AgentActionKind.KILL_SESSION, params


async def _kill(
    db: AsyncSession,
    actor: Principal,
    row: AgentSession,
    now: datetime,
    settings: Settings,
    *,
    kill_unmanaged: bool,
) -> tuple[KillOutcome, str | None]:
    """Try to end the session on its machine. Never raises: whatever the machine's
    state, the archive goes ahead and says what happened here."""
    if row.status is SessionStatus.DONE:
        return "already_ended", None
    machine = await db.scalar(
        select(Machine).where(Machine.name == row.machine, Machine.revoked_at.is_(None))
    )
    if machine is None:
        return "not_found", None
    found = await _kill_params(db, row, machine, now, kill_unmanaged=kill_unmanaged)
    if isinstance(found, str):
        return found, None
    kind, params = found
    return await _dispatch_end(db, actor, machine, kind, params, settings)


async def _dispatch_end(
    db: AsyncSession,
    actor: Principal,
    machine: Machine,
    kind: AgentActionKind,
    params: dict[str, Any],
    settings: Settings,
) -> tuple[KillOutcome, str | None]:
    """Queue the action that ends a session; a refusal is an outcome, never raised."""
    try:
        # A savepoint: a refusal must not take the caller's write down with it.
        async with db.begin_nested():
            action = await agent_dispatch.dispatch(
                db, machine.machine_id, kind, params, actor=actor, settings=settings
            )
    except agent_dispatch.DispatchRefused:
        return "agent_offline", None
    except NotFound:
        return "not_found", None
    except Invalid:
        # A session id the agent protocol does not take (not a UUID).
        return "unsupported", None
    return "sent", action.action_id


async def archive_session(
    db: AsyncSession,
    actor: Principal,
    session_id: str,
    settings: Settings,
    *,
    now: datetime | None = None,
    kill_unmanaged: bool = True,
) -> Archived:
    """Archive the session: it leaves the live lists and counts, the tasks it holds go
    back to the queue, and it is stopped on its machine when it has not ended (best
    effort: an offline agent or an old one leaves it running, archived all the same).
    ``kill_unmanaged=False`` (the sweep) never kills a session a human started: only a
    person decides that. Idempotent; the caller commits. ``now`` is a seam for tests."""
    now = now or utcnow()
    row = await db.get(AgentSession, session_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFound("unknown session")
    if row.archived_at is not None:
        return Archived(row=row, kill=None, action_id=None)
    row.archived_at = now
    row.archived_by = actor.id
    await db.flush()
    released = await _release_leases(db, actor, session_id, now, settings)
    kill, action_id = await _kill(db, actor, row, now, settings, kill_unmanaged=kill_unmanaged)
    audit.record(
        db,
        actor,
        "session.archive",
        target=session_id,
        payload={"kill": kill, "action_id": action_id, "released": released},
        detail=audit.detail(kill=kill, machine=row.machine),
    )
    await announce(db, row, settings)
    return Archived(row=row, kill=kill, action_id=action_id)


async def close_session(
    db: AsyncSession, actor: Principal, session_id: str, settings: Settings
) -> Closed:
    """End an archived session Beacon started on its machine: its agent stops it, and kills
    its tmux session (or process) if it does not leave within ``CLOSE_GRACE_S``. That frees
    the slot the agent counts it in. Conflict for a session that is not archived (archiving
    ends it too) or that a human started (its agent only touches sessions it started).
    The caller commits."""
    row = await db.get(AgentSession, session_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFound("unknown session")
    if row.archived_at is None:
        raise Conflict("archive the session first")
    if row.session_id not in await started_by_beacon(db, [row.session_id]):
        raise Conflict("only a session Beacon started can be closed")
    machine = await db.scalar(
        select(Machine).where(Machine.name == row.machine, Machine.revoked_at.is_(None))
    )
    if machine is None:
        kill: KillOutcome = "not_found"
        action_id = None
    else:
        # Whatever the status says: it may not have heard the session end, and an agent that
        # no longer runs the session answers "already exited" without touching anything.
        kill, action_id = await _dispatch_end(
            db,
            actor,
            machine,
            AgentActionKind.STOP_SESSION,
            {"session_id": row.session_id, "grace_s": CLOSE_GRACE_S},
            settings,
        )
    audit.record(
        db,
        actor,
        "session.close",
        target=session_id,
        payload={"kill": kill, "action_id": action_id},
        detail=audit.detail(kill=kill, machine=row.machine),
    )
    return Closed(row=row, kill=kill, action_id=action_id)


async def unarchive_session(
    db: AsyncSession, actor: Principal, session_id: str, settings: Settings
) -> AgentSession:
    """Bring an archived session back to the live lists. Idempotent; the caller commits."""
    row = await db.get(AgentSession, session_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFound("unknown session")
    if row.archived_at is None:
        return row
    row.archived_at = None
    row.archived_by = None
    await db.flush()
    audit.record(db, actor, "session.unarchive", target=session_id)
    await announce(db, row, settings)
    return row
