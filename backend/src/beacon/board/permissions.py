"""A session's tool permissions on its task: the operator's answer to a
permission request, and taking a grant back.

The rules every Board service follows are in ``tasks.py``.
"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.board import grants, tasks
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.tasks import HELD_TASK_STATUSES
from beacon.errors import Conflict, Forbidden, Invalid, NotFound
from beacon.models import Assignment, ToolGrant


async def answer_permission(
    db: AsyncSession,
    actor: Principal,
    session_id: str,
    tool_name: str,
    ttl_seconds: int | None = None,
    *,
    task_id: str | None = None,
    settings: Settings,
) -> ToolGrant:
    """Let this session's next requests for ``tool_name`` through, briefly.

    Only a human may do this (ADR-037 forbids setting ``answer_permission``
    to ``auto``, so a confirmed chat action passes the approving human). The
    tool must be on the allowlist of the task the session holds right now.
    It cannot answer the prompt already on screen: that hook returned within
    seconds. ``task_id``, when given, must be the task the session holds.
    """
    if actor.kind != "human":
        raise Forbidden("only a human can answer a permission request")
    if not settings.permissions_enabled:
        raise Conflict("tool grants are switched off (BEACON_PERMISSIONS_ENABLED)")
    tool = grants.check_tool(tool_name)
    cap = settings.permission_answer_ttl_seconds
    if ttl_seconds is not None and ttl_seconds <= 0:
        raise Invalid("ttl_seconds must be positive")
    ttl = timedelta(seconds=min(ttl_seconds or cap, cap))

    held = await db.scalar(
        select(Assignment.task_id).where(
            Assignment.session_id == session_id, Assignment.released_at.is_(None)
        )
    )
    if held is None:
        raise NotFound("that session holds no task")
    if task_id is not None and held != task_id:
        raise Conflict("that task is not held by a session")
    task = await tasks.lock_task(db, held)
    lease = await db.scalar(
        select(Assignment)
        .where(
            Assignment.task_id == held,
            Assignment.session_id == session_id,
            Assignment.released_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    if lease is None or task.status not in HELD_TASK_STATUSES:
        raise Conflict("the session no longer holds that task")
    if tool not in grants.parse_tools(task.permitted_tools):
        raise Forbidden(f"{tool} is not one of this task's permitted tools")

    grant = grants.new_grant(
        lease.assignment_id, tool, actor, reason="answer_permission", now=utcnow(), ttl=ttl
    )
    db.add(grant)
    await db.flush()
    audit.record(
        db,
        actor,
        "task.grant",
        target=task.task_id,
        payload={"session_id": session_id, "tool": tool, "ttl_seconds": ttl.total_seconds()},
        # ``tool`` passed the task's permitted_tools, which only the owner sets.
        detail=audit.detail(
            tool=tool,
            ttl_seconds=int(ttl.total_seconds()),
            session=audit.if_matches(session_id),
        ),
    )
    await tasks.announce(db, task)
    return grant


async def revoke_grant(db: AsyncSession, actor: Principal, task_id: str, grant_id: str) -> None:
    """End one grant now. Idempotent: revoking a revoked grant changes nothing."""
    tasks.check_actor(actor)
    task = await tasks.lock_task(db, task_id)
    grant = await db.scalar(
        select(ToolGrant)
        .join(Assignment, Assignment.assignment_id == ToolGrant.assignment_id)
        .where(ToolGrant.grant_id == grant_id, Assignment.task_id == task_id)
    )
    if grant is None:
        raise NotFound(f"no grant {grant_id!r} on task {task_id!r}")
    if grant.revoked_at is not None:
        return
    grant.revoked_at = utcnow()
    await db.flush()
    audit.record(
        db,
        actor,
        "task.grant_revoke",
        target=task_id,
        payload={"grant_id": grant_id},
        detail=audit.detail(grant=grant_id),
    )
    await tasks.announce(db, task)
