"""Where Beacon starts a session: the folder a project last ran in on a machine."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.models import AgentSession


async def latest_project_folder(db: AsyncSession, project_id: str, machine_name: str) -> str | None:
    """The folder of the project's most recent session on this machine that
    reported one, or None.

    A session starts where the machine itself reported work for the project,
    never in a path a caller (the chat's model, a panel request) chose. The
    agent still checks the folder against its allowed roots.
    """
    return await db.scalar(
        select(AgentSession.cwd)
        .where(
            AgentSession.project_id == project_id,
            AgentSession.machine == machine_name,
            AgentSession.cwd.is_not(None),
        )
        .order_by(AgentSession.last_event_received_at.desc())
        .limit(1)
    )


async def project_folder_machines(db: AsyncSession, project_id: str) -> list[str]:
    """The machines where ``latest_project_folder`` knows a folder of the
    project, by name."""
    rows = await db.scalars(
        select(AgentSession.machine)
        .where(AgentSession.project_id == project_id, AgentSession.cwd.is_not(None))
        .distinct()
        .order_by(AgentSession.machine)
    )
    return list(rows)
