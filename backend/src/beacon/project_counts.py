"""What the panel shows about each project: its counts of sessions, tasks and
ledger proposals, and the staleness threshold each project uses.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.domain.status import SessionStatus, StaleThresholds
from beacon.domain.tasks import TERMINAL_TASK_STATUSES
from beacon.ledger.queries import pending_live
from beacon.models import AgentSession, KbPage, LedgerCurrent, LedgerEntry, Project, Task


def _no_sessions() -> dict[SessionStatus, int]:
    return {status: 0 for status in SessionStatus}


@dataclass(frozen=True, slots=True)
class ProjectCounts:
    """What the panel's project cards and headers show. The defaults are the
    numbers of a project with nothing in it."""

    # Every status is a key, done sessions included (a session that ended is
    # still part of the project's history).
    sessions_by_status: dict[SessionStatus, int] = field(default_factory=_no_sessions)
    # Tasks that are not done or cancelled (failed and review still need someone).
    open_tasks: int = 0
    # Proposals waiting for a verdict: the review queue's rule, so an archived
    # project (whose ledger is read-only) has none.
    pending_proposals: int = 0
    oldest_pending_at: datetime | None = None
    # KB pages the owner marked shared: the Knowledge tab's "shared" tile.
    kb_shared: int = 0

    @property
    def session_count(self) -> int:
        return sum(self.sessions_by_status.values())


async def counts_by_project(
    db: AsyncSession, project_id: str | None = None
) -> dict[str, ProjectCounts]:
    """The panel's counts per project: four grouped queries however many
    projects there are, or for just ``project_id``. A project with nothing to
    count has no key; use ``ProjectCounts()`` for it."""
    sessions: dict[str, dict[SessionStatus, int]] = {}
    session_rows = (
        select(AgentSession.project_id, AgentSession.status, func.count())
        .where(AgentSession.archived_at.is_(None))
        .group_by(AgentSession.project_id, AgentSession.status)
    )
    task_rows = select(Task.project_id, func.count()).group_by(Task.project_id)
    # One row per subject with a proposal waiting; the left join to the ledger
    # brings that proposal's time, and min() picks the oldest of them.
    pending_rows = (
        select(LedgerCurrent.project_id, func.count(), func.min(LedgerEntry.recorded_at))
        .join(Project, Project.project_id == LedgerCurrent.project_id)
        .outerjoin(
            LedgerEntry,
            and_(
                LedgerEntry.project_id == LedgerCurrent.project_id,
                LedgerEntry.seq == LedgerCurrent.pending_seq,
            ),
        )
        .where(pending_live())
        .group_by(LedgerCurrent.project_id)
    )
    # Same predicate as retrieval/inventory.py's shared count.
    kb_rows = (
        select(KbPage.project_id, func.count())
        .where(KbPage.deleted_at.is_(None), KbPage.shared_body.is_not(None))
        .group_by(KbPage.project_id)
    )
    if project_id is not None:
        session_rows = session_rows.where(AgentSession.project_id == project_id)
        task_rows = task_rows.where(Task.project_id == project_id)
        pending_rows = pending_rows.where(LedgerCurrent.project_id == project_id)
        kb_rows = kb_rows.where(KbPage.project_id == project_id)
    else:
        # NULL project ids (unassigned) are not a project's.
        session_rows = session_rows.where(AgentSession.project_id.is_not(None))
        task_rows = task_rows.where(Task.project_id.is_not(None))
        kb_rows = kb_rows.where(KbPage.project_id.is_not(None))

    for pid, status, n in await db.execute(session_rows):
        if pid is not None:  # the WHERE excludes NULL; this tells mypy
            sessions.setdefault(pid, _no_sessions())[status] = n
    open_tasks = {
        pid: n
        for pid, n in await db.execute(task_rows.where(Task.status.not_in(TERMINAL_TASK_STATUSES)))
        if pid is not None
    }
    pending = {pid: (n, oldest) for pid, n, oldest in await db.execute(pending_rows)}
    kb_shared = {pid: n for pid, n in await db.execute(kb_rows) if pid is not None}

    ids = sessions.keys() | open_tasks.keys() | pending.keys() | kb_shared.keys()
    return {
        pid: ProjectCounts(
            sessions_by_status=sessions.get(pid) or _no_sessions(),
            open_tasks=open_tasks.get(pid, 0),
            pending_proposals=pending.get(pid, (0, None))[0],
            oldest_pending_at=pending.get(pid, (0, None))[1],
            kb_shared=kb_shared.get(pid, 0),
        )
        for pid in ids
    }


async def stale_thresholds(
    db: AsyncSession, project_ids: Iterable[str | None], default: timedelta
) -> StaleThresholds:
    """The staleness thresholds of a batch of sessions' projects, in one
    query however many sessions (none when no session has a project).
    ``default`` is the server's, ``Settings.stale_after``."""
    wanted = {project_id for project_id in project_ids if project_id is not None}
    if not wanted:
        return StaleThresholds(default)
    rows = await db.execute(
        select(Project.project_id, Project.stale_after_seconds).where(
            Project.project_id.in_(wanted), Project.stale_after_seconds.is_not(None)
        )
    )
    overrides = {project_id: seconds for project_id, seconds in rows if seconds is not None}
    return StaleThresholds(default, overrides)


async def stale_after_for(
    db: AsyncSession, project_id: str | None, default: timedelta
) -> timedelta:
    """The staleness threshold of one session's project."""
    thresholds = await stale_thresholds(db, [project_id], default)
    return thresholds.for_project(project_id)
