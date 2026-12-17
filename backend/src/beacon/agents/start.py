"""Start a session from a project in the panel.

The same path the chat's ``start_session`` takes (a folder the machine itself
reported for the project, then ``dispatch``), but asked by a person: the
request names a machine, a tool and optionally a prompt and a model, never a
folder.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents import dispatch, presence
from beacon.agents.folders import latest_project_folder
from beacon.agents.protocol import Tool
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.agents import AgentActionKind
from beacon.errors import Conflict, NotFound, Unprocessable
from beacon.models import AgentAction, Machine, Project


async def start_project_session(
    db: AsyncSession,
    settings: Settings,
    *,
    actor: Principal,
    slug: str,
    machine_name: str,
    tool: Tool = "claude",
    prompt: str | None = None,
    model: str | None = None,
) -> AgentAction:
    """Queue a ``start_session`` for the project on the machine (the caller
    commits). Raises NotFound (project, machine), Conflict (agents off, no
    agent, no folder, no capability for the tool), Unprocessable (a headless
    run without a prompt) and Invalid (the agent's params rules)."""
    project_id = await db.scalar(select(Project.project_id).where(Project.slug == slug))
    if project_id is None:
        raise NotFound(f"no project with slug {slug!r}")
    machine = await db.scalar(
        select(Machine).where(Machine.name == machine_name, Machine.revoked_at.is_(None))
    )
    if machine is None:
        raise NotFound(f"no machine named {machine_name!r}")
    if not settings.agent_enabled:
        raise dispatch.DispatchRefused(dispatch.AGENTS_OFF)
    conn = await presence.online_connection(db, machine.machine_id, utcnow())
    if conn is None:
        raise dispatch.DispatchRefused(f"no agent connected for {machine.name}")
    caps = conn.capabilities or {}

    if tool == "omp":
        # OMP runs in a terminal only; dispatch refuses an agent without it.
        mode = "interactive"
    elif caps.get("interactive"):
        mode = "interactive"
    else:
        mode = "headless"
        if prompt is None:
            raise Unprocessable(
                f"{machine.name}'s agent cannot open a terminal, so it can only run a prompt: "
                "write one"
            )

    cwd = await latest_project_folder(db, project_id, machine.name)
    if cwd is None:
        raise Conflict(
            f"no folder known for project {slug!r} on {machine.name}: "
            "start a session there by hand once, then try again"
        )
    params: dict[str, Any] = {"mode": mode, "cwd": cwd}
    if tool == "omp":
        params["tool"] = tool
    if prompt is not None:
        params["prompt"] = prompt
    if model is not None:
        params["model"] = model
    return await dispatch.dispatch(
        db,
        machine.machine_id,
        AgentActionKind.START_SESSION,
        params,
        actor=actor,
        settings=settings,
    )
