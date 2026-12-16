"""Session summaries and the session writes shared by the panel route and the
chat's ``ack_session`` action, so both acknowledge an alert by exactly the
same rule and every list, frame and answer builds summaries the same way."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import project_counts
from beacon.agents.linking import started_by_beacon
from beacon.board.messages import reply_blocked
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.status import WAITING_LOOKBACK, SessionStatus, WaitingFor, waiting_for
from beacon.errors import NotFound
from beacon.models import AgentSession, Event
from beacon.realtime.bus import notify
from beacon.sessions.views import SessionSummary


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
    row = await db.get(AgentSession, session_id)
    if row is None:
        raise NotFound("unknown session")
    now = utcnow()
    # Never in the future (that would silence events not yet received), and
    # never moving an earlier acknowledgement backwards.
    acked_at = min(seen_event_received_at, now)
    if row.acked_at is None or row.acked_at < acked_at:
        row.acked_at = acked_at
    await db.flush()
    await announce(db, row, settings)
    return row
