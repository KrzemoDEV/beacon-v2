"""The machine agent (PLAN-009): its connections and the actions sent to it."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.agents import PLATFORMS, AgentActionKind, AgentActionState
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in

# --- the machine agent (PLAN-009) ---------------------------------------------------


class AgentConnection(Base):
    """A machine's agent connection: the current one, or the last one.

    One row per machine, overwritten on every connect. Presence is
    ``disconnected_at IS NULL`` and a recent heartbeat
    (``beacon/agents/presence.py``).
    """

    __tablename__ = "agent_connections"

    machine_id: Mapped[str] = mapped_column(
        Text, ForeignKey("machines.machine_id", ondelete="CASCADE"), primary_key=True
    )
    conn_id: Mapped[str] = mapped_column(Text)
    connected_at: Mapped[datetime] = mapped_column(Timestamp)
    disconnected_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The WebSocket close code, when Beacon knows it (4401 revoked, ...).
    close_code: Mapped[int | None] = mapped_column(Integer)
    last_heartbeat_at: Mapped[datetime] = mapped_column(Timestamp)
    agent_version: Mapped[str] = mapped_column(Text)
    protocol_version: Mapped[int] = mapped_column(Integer)
    platform: Mapped[str] = mapped_column(Text)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONB)
    managed_sessions: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    __table_args__ = (CheckConstraint(f"platform IN {sql_in(list(PLATFORMS))}", name="platform"),)


AGENT_ACTION_KINDS = [kind.value for kind in AgentActionKind]
AGENT_ACTION_STATES = [state.value for state in AgentActionState]


class AgentAction(Base):
    """One action sent (or to be sent) to a machine's agent.

    ``action_id`` (a UUID made by Beacon) is the only correlation key and the
    idempotency key: an agent that sees the same id twice answers with the
    stored result instead of running it again.
    """

    __tablename__ = "agent_actions"

    action_id: Mapped[str] = mapped_column(Text, primary_key=True)
    machine_id: Mapped[str] = mapped_column(
        Text, ForeignKey("machines.machine_id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    params_digest: Mapped[str] = mapped_column(Text)
    # The session it starts, feeds or stops (start_session: the id the agent
    # chose, copied from its result). "Started by Beacon" is a join on it.
    session_id: Mapped[str | None] = mapped_column(Text)
    proposal_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("proposals.proposal_id", ondelete="SET NULL")
    )
    actor_kind: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    sent_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_agent_actions_machine_state", "machine_id", "state"),
        Index("ix_agent_actions_machine_created", "machine_id", "created_at"),
        Index("ix_agent_actions_session_id", "session_id"),
        CheckConstraint(f"kind IN {sql_in(AGENT_ACTION_KINDS)}", name="kind"),
        CheckConstraint(f"state IN {sql_in(AGENT_ACTION_STATES)}", name="state"),
        CheckConstraint(f"actor_kind IN {ACTOR_KINDS_SQL}", name="actor_kind"),
    )
