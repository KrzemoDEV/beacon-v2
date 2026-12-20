"""Start a session from the panel: for a project, or for a queued task.

The same path the chat's ``start_session`` takes (a folder the machine itself
reported for the project, then ``dispatch``), but asked by a person: the
request names a machine, a tool and optionally a prompt and a model, never a
folder.

A start for a task (the Assign dialog's "New session") also picks the new
session's id, so its first event can lease it the task
(``board/task_starts.py``). Its prompt is a fixed line of Beacon's: the brief
itself reaches the session the way every brief does, fenced as data on the
hook's answer, never typed in with the person's authority.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents import dispatch, presence
from beacon.agents.folders import latest_project_folder
from beacon.agents.protocol import Tool
from beacon.auth.principals import Principal
from beacon.board import leases, task_starts
from beacon.board import tasks as board_tasks
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.agents import AgentActionKind
from beacon.errors import Conflict, NotFound, Unprocessable
from beacon.models import AgentAction, Machine, Project, TaskStart


def kickoff_prompt(task_id: str) -> str:
    """What a session started for a task is told to do. Beacon's own words
    only: nothing a session or a task's author wrote is typed into it."""
    return (
        f"Beacon started this session for task {task_id}. Its brief, with the "
        "acceptance criteria, is in the Beacon context of this session: work on "
        "it now, and report with the Beacon task_report tool when you are done. "
        "If you cannot see the brief, say so and stop."
    )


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
    return await start_session(
        db,
        settings,
        actor=actor,
        project_id=project_id,
        machine_name=machine_name,
        tool=tool,
        prompt=prompt,
        model=model,
    )


async def start_task_session(
    db: AsyncSession,
    settings: Settings,
    *,
    actor: Principal,
    task_id: str,
    machine_name: str,
    tool: Tool = "claude",
    model: str | None = None,
    knowledge: str | None = None,
    session_id: str | None = None,
) -> TaskStart:
    """Start a new session for a queued task and remember it, to lease the
    task to the session on its first event (the caller commits).

    Checked before anything is sent: the task could be assigned now (queued,
    dependency done, attempts left), it has a project, the machine fits its
    pin, no other start of it is open, and the machine's agent can take a
    session id. ``session_id``: the one the knowledge pack was built for
    (else a new one). Raises like ``start_project_session``.
    """
    task = await board_tasks.lock_task(db, task_id)
    await leases.check_startable(db, actor, task)
    if task.project_id is None:
        raise Conflict("the task has no project, so Beacon does not know where to start a session")
    if task.machine is not None and task.machine != machine_name:
        raise Conflict(f"task is pinned to machine {task.machine!r}")
    if await task_starts.open_start(db, task_id) is not None:
        raise Conflict("a session is already being started for this task")
    session_id = session_id or str(uuid.uuid4())
    action = await start_session(
        db,
        settings,
        actor=actor,
        project_id=task.project_id,
        machine_name=machine_name,
        tool=tool,
        prompt=kickoff_prompt(task_id),
        model=model,
        session_id=session_id,
    )
    return await task_starts.record(
        db,
        actor,
        task_id=task_id,
        action=action,
        session_id=session_id,
        machine=machine_name,
        tool=tool,
        knowledge=knowledge,
    )


async def start_session(
    db: AsyncSession,
    settings: Settings,
    *,
    actor: Principal,
    project_id: str,
    machine_name: str,
    tool: Tool = "claude",
    prompt: str | None = None,
    model: str | None = None,
    session_id: str | None = None,
) -> AgentAction:
    """Queue a ``start_session`` for the project on the machine, in the
    project's folder there (the caller commits). ``session_id``: the new
    session's id, chosen by Beacon; refused (409) by an agent that cannot
    take one."""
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
    if session_id is not None and not caps.get("preset_session_id"):
        raise dispatch.DispatchRefused(
            f"{machine.name}'s agent cannot start a session for a task: update beacon-agent"
        )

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
        slug = await db.scalar(select(Project.slug).where(Project.project_id == project_id))
        raise Conflict(
            f"no folder known for project {slug or project_id!r} on {machine.name}: "
            "start a session there by hand once, then try again"
        )
    params: dict[str, Any] = {"mode": mode, "cwd": cwd}
    if tool == "omp":
        params["tool"] = tool
    if prompt is not None:
        params["prompt"] = prompt
    if model is not None:
        params["model"] = model
    if session_id is not None:
        params["session_id"] = session_id
    return await dispatch.dispatch(
        db,
        machine.machine_id,
        AgentActionKind.START_SESSION,
        params,
        actor=actor,
        settings=settings,
    )
