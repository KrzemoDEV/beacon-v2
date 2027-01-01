"""The session sweeps: archive sessions that have been silent for days, and hand back
the ones that did not go on after Beacon answered their Stop.

The archive sweep is a periodic worker job (``session_archive_sweep``, hourly). A session whose last
event was received more than ``BEACON_SESSION_ARCHIVE_AFTER_DAYS`` ago is archived
as ``system``, exactly as a human's archive would do it (``archive_session``): it
leaves the live lists and counts, and its machine's agent is asked to end it when
it has not ended (best effort: an agent offline right now never hears of it).

The threshold is at least 7 days, the longest staleness threshold, so the lease
sweep has already taken back any task such a session held.

``answered_stop_sweep`` (every 30 s) looks at sessions set to ``working`` because their
Stop was answered with a brief, a reply or a note. The CLI may not have used the answer
(it waits only a moment, and the reporter can time out), and then nothing else is ever
reported: after ``CONTINUES_WITHIN`` without an event the session is ``ready``. A session
that is only slow to start goes back to ``working`` with its next event.

``FOR UPDATE ... SKIP LOCKED`` and a batch, like the lease sweep: a row another
writer holds is left for the next run. ``now`` is a parameter so tests pass any
moment they like.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import SYSTEM
from beacon.config import Settings
from beacon.domain.status import CONTINUES_WITHIN, SessionStatus
from beacon.models import AgentSession
from beacon.sessions.service import announce, archive_session
from beacon.worker.registry import JobContext, periodic

# Per run; anything left over is taken by the next run.
BATCH = 200
HOUR = 3600


@dataclass
class ArchiveReport:
    # (session_id, kill outcome) for every session archived.
    archived: list[tuple[str, str | None]] = field(default_factory=list)


async def sweep_sessions(db: AsyncSession, now: datetime, *, settings: Settings) -> ArchiveReport:
    """Archive every session that is due (the caller commits)."""
    cutoff = now - timedelta(days=settings.session_archive_after_days)
    due = await db.scalars(
        select(AgentSession.session_id)
        .where(AgentSession.archived_at.is_(None), AgentSession.last_event_received_at < cutoff)
        .order_by(AgentSession.last_event_received_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    )
    report = ArchiveReport()
    for session_id in list(due):
        archived = await archive_session(
            db, SYSTEM, session_id, settings, now=now, kill_unmanaged=False
        )
        report.archived.append((session_id, archived.kill))
    return report


async def sweep_answered_stops(db: AsyncSession, now: datetime, *, settings: Settings) -> list[str]:
    """Make every session that did not go on after its answered Stop ``ready``; their ids
    (the caller commits)."""
    stopped = await db.scalars(
        select(AgentSession)
        .where(AgentSession.continued_at < now - CONTINUES_WITHIN)
        .order_by(AgentSession.continued_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    )
    swept = []
    for row in stopped.all():
        row.status = SessionStatus.READY
        row.continued_at = None
        await announce(db, row, settings)
        swept.append(row.session_id)
    return swept


@periodic("answered_stop_sweep", every=30, timeout=30)
async def answered_stop_sweep(ctx: JobContext) -> None:
    await sweep_answered_stops(ctx.db, ctx.now, settings=ctx.settings)


@periodic("session_archive_sweep", every=HOUR, timeout=60)
async def session_archive_sweep(ctx: JobContext) -> None:
    await sweep_sessions(ctx.db, ctx.now, settings=ctx.settings)
