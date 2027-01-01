"""Which sessions were started by Beacon (through a machine agent).

No column on ``sessions``: the agent chose the session id (``--session-id``)
and reported it in its ``start_session`` result, so "started by Beacon" is
a join. Ingest stays as it was. The join also requires the session to be
reported by the **same** machine the action went to: sessions are owned by
their first machine, and a hook from another machine with that id is not
linked.
"""

import re

from sqlalchemy import ColumnElement, and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.domain.agents import AgentActionKind, AgentActionState
from beacon.models import AgentAction, AgentSession, Machine

# The name the agent gives a session's tmux session (``beacon-`` and the first 8 characters of
# its id). It ends up in a command a person pastes into a terminal, so nothing else passes.
TMUX_SESSION = re.compile(r"beacon-[0-9a-f]{8}")


async def tmux_session(db: AsyncSession, session_id: str) -> str | None:
    """The tmux session a Beacon-started session runs in, from the result of the
    ``start_session`` that started it: None for a headless run, a session a human started,
    or a start that has not succeeded. The name is the agent's own text: it is kept only
    when it has the shape the agent gives."""
    name = await db.scalar(
        select(AgentAction.result["tmux_session"].as_string())
        .join(Machine, Machine.machine_id == AgentAction.machine_id)
        .join(
            AgentSession,
            and_(
                AgentSession.session_id == AgentAction.session_id,
                AgentSession.machine == Machine.name,
            ),
        )
        .where(
            AgentAction.kind == AgentActionKind.START_SESSION.value,
            AgentAction.session_id == session_id,
            AgentAction.state == AgentActionState.SUCCEEDED.value,
        )
        .order_by(AgentAction.created_at.desc())
        .limit(1)
    )
    return name if name is not None and TMUX_SESSION.fullmatch(name) else None


def started_by_beacon_clause() -> ColumnElement[bool]:
    """``started_by_beacon`` as SQL, for the ``sessions`` row of the query around it."""
    return (
        exists()
        .where(
            AgentAction.session_id == AgentSession.session_id,
            AgentAction.kind == AgentActionKind.START_SESSION.value,
            Machine.machine_id == AgentAction.machine_id,
            Machine.name == AgentSession.machine,
        )
        .correlate(AgentSession)
    )


async def started_by_beacon(db: AsyncSession, session_ids: list[str]) -> set[str]:
    if not session_ids:
        return set()
    rows = await db.scalars(
        select(AgentAction.session_id)
        .join(Machine, Machine.machine_id == AgentAction.machine_id)
        .join(
            AgentSession,
            and_(
                AgentSession.session_id == AgentAction.session_id,
                AgentSession.machine == Machine.name,
            ),
        )
        .where(
            AgentAction.kind == AgentActionKind.START_SESSION.value,
            AgentAction.session_id.in_(session_ids),
        )
    )
    return {session_id for session_id in rows if session_id is not None}
