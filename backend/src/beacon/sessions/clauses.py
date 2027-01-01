"""The session rules the board counts, as SQL, and the one grouped count built
on them.

``domain.status.is_stale`` and ``is_alerting`` judge one loaded row; the
clauses here say the same in SQL so the database counts without sending every
session. Both spellings live side by side so they change together
(``tests/test_session_clauses.py`` checks they agree row for row).
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents.linking import started_by_beacon_clause
from beacon.domain.status import ALERT_STATUSES, QUIET_STATUSES, TOOL_CALL_MAX, SessionStatus
from beacon.models import AgentSession, Project, Timestamp


def stale_clause(now: datetime, default: timedelta) -> ColumnElement[bool]:
    """``is_stale`` as SQL: quiet for longer than the project's own threshold,
    else ``default``; a session in ``QUIET_STATUSES`` is never stale. Needs
    ``projects`` outer-joined to ``sessions`` (a session without a project still
    counts)."""
    threshold = func.coalesce(Project.stale_after_seconds * timedelta(seconds=1), default)
    at = literal(now, Timestamp)
    return and_(
        AgentSession.status.not_in(QUIET_STATUSES),
        AgentSession.last_event_received_at < at - threshold,
        # A tool call in flight keeps the session live up to TOOL_CALL_MAX.
        or_(
            AgentSession.tool_call_since.is_(None),
            AgentSession.tool_call_since < at - TOOL_CALL_MAX,
        ),
    )


def alerting_clause() -> ColumnElement[bool]:
    """``is_alerting`` as SQL: needs a human, and nobody acknowledged it since
    its last event."""
    return and_(
        or_(
            AgentSession.status.in_(ALERT_STATUSES),
            and_(AgentSession.status == SessionStatus.DONE, started_by_beacon_clause()),
        ),
        or_(
            AgentSession.acked_at.is_(None),
            AgentSession.acked_at < AgentSession.last_event_received_at,
        ),
    )


@dataclass(slots=True)
class Tally:
    """Counts over a group of sessions."""

    by_status: Counter[SessionStatus] = field(default_factory=Counter)
    stale: int = 0
    alerting: int = 0
    # The earliest ``last_event_received_at`` among the alerting ones.
    oldest_alert_at: datetime | None = None
    # The distinct ``tool`` values the sessions reported.
    tools: set[str] = field(default_factory=set)

    @property
    def live(self) -> int:
        """Sessions that are not done."""
        return sum(n for status, n in self.by_status.items() if status is not SessionStatus.DONE)

    def add(
        self,
        status: SessionStatus,
        tool: str,
        *,
        count: int,
        stale: int,
        alerting: int,
        oldest_alert_at: datetime | None,
    ) -> None:
        self.by_status[status] += count
        self.stale += stale
        self.alerting += alerting
        self.tools.add(tool)
        if oldest_alert_at is not None and (
            self.oldest_alert_at is None or oldest_alert_at < self.oldest_alert_at
        ):
            self.oldest_alert_at = oldest_alert_at


@dataclass(slots=True)
class SessionTallies:
    total: Tally = field(default_factory=Tally)
    # Sessions without a project are in ``total`` and their machine's tally only.
    by_project: dict[str, Tally] = field(default_factory=dict)
    by_machine: dict[str, Tally] = field(default_factory=dict)


async def tally_sessions(
    db: AsyncSession, where: ColumnElement[bool], *, now: datetime, default_stale: timedelta
) -> SessionTallies:
    """Counts of the sessions ``where`` selects, overall, per project and per
    machine, in one grouped query however many sessions there are.
    ``default_stale`` is the server's threshold, ``Settings.stale_after``."""
    stale, alerting = stale_clause(now, default_stale), alerting_clause()
    rows = await db.execute(
        select(
            AgentSession.project_id,
            AgentSession.machine,
            AgentSession.tool,
            AgentSession.status,
            func.count(),
            func.count().filter(stale),
            func.count().filter(alerting),
            func.min(AgentSession.last_event_received_at).filter(alerting),
        )
        .outerjoin(Project, Project.project_id == AgentSession.project_id)
        .where(where)
        .group_by(
            AgentSession.project_id, AgentSession.machine, AgentSession.tool, AgentSession.status
        )
    )
    tallies = SessionTallies()
    for project_id, machine, tool, status, count, stale_count, alerting_count, oldest in rows:
        groups = [tallies.total, tallies.by_machine.setdefault(machine, Tally())]
        if project_id is not None:
            groups.append(tallies.by_project.setdefault(project_id, Tally()))
        for tally in groups:
            tally.add(
                status,
                tool,
                count=count,
                stale=stale_count,
                alerting=alerting_count,
                oldest_alert_at=oldest,
            )
    return tallies
