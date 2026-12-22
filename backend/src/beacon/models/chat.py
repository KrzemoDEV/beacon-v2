"""The AI chat: conversations, messages, proposals and action policies."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from beacon.db import Base
from beacon.domain.actions import (
    HARD_FLOOR,
    MESSAGE_ROLES,
    MESSAGE_STATES,
    ActionName,
    Policy,
    ProposalStatus,
)
from beacon.domain.chat_turns import TURN_EVENT_KINDS, TurnStatus
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in

# --- the AI chat: conversations, messages, proposals, action policies ----------

ACTION_NAMES = [a.value for a in ActionName]
FLOOR_NAMES = sorted(a.value for a in HARD_FLOOR)


class Conversation(Base):
    """One chat thread with the orchestrator model."""

    __tablename__ = "conversations"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    # The per-conversation model switch (ADR-033); None means the default.
    model: Mapped[str | None] = mapped_column(Text)
    # Older messages compacted by the fast model; it covers seq <= summary_upto_seq.
    summary: Mapped[str | None] = mapped_column(Text)
    summary_upto_seq: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)
    archived_at: Mapped[datetime | None] = mapped_column(Timestamp)

    # A relationship is a Python-side link, not a column: ``conversation
    # .messages`` is the list of its ChatMessage rows, in seq order.
    # lazy="raise": async SQLAlchemy cannot load it implicitly, so reading it
    # without asking for it up front (selectinload) is an error, not a
    # hidden query. passive_deletes: the database's ON DELETE CASCADE
    # removes the messages; SQLAlchemy need not load them first.
    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation",
        order_by="ChatMessage.seq",
        lazy="raise",
        passive_deletes=True,
    )

    __table_args__ = (Index("ix_conversations_updated_at", "updated_at"),)


class ChatMessage(Base):
    """One message of a conversation: the human's, the model's, a tool's
    result, or the outcome of a proposal (``action_result``)."""

    __tablename__ = "messages"

    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        Text, ForeignKey("conversations.conversation_id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    # An assistant message's tool calls, as the OpenAI API shapes them.
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # A tool message answers this call of this tool.
    tool_call_id: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(Text)
    # The model that wrote an assistant message (the panel labels each one).
    model: Mapped[str | None] = mapped_column(Text)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    # The content carries fenced session text (a session's own words).
    untrusted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A tool message's one-line summary (the server-built ``preview`` the
    # stream sent) and whether the tool answered; NULL on other roles.
    preview: Mapped[str | None] = mapped_column(Text)
    tool_ok: Mapped[bool | None] = mapped_column(Boolean)
    # An action_result message's outcome, written by Beacon alone (the
    # executor), never from model output: ``ai.notices.ActionNotice``. NULL
    # on other roles and on notices written before revision 0038.
    notice: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # An assistant message is written as "interrupted" when it starts and
    # becomes "complete" when it ends, so a crash mid-stream leaves it marked.
    state: Mapped[str] = mapped_column(Text, server_default=text("'complete'"))
    created_at: Mapped[datetime] = mapped_column(Timestamp)

    conversation: Mapped[Conversation] = relationship(back_populates="messages", lazy="raise")

    __table_args__ = (
        UniqueConstraint("conversation_id", "seq"),
        CheckConstraint(f"role IN {sql_in(list(MESSAGE_ROLES))}", name="role"),
        CheckConstraint(f"state IN {sql_in(list(MESSAGE_STATES))}", name="state"),
    )


class ChatTurn(Base):
    """One turn of the model in a conversation: queued by the app, run once by
    a worker (``ai.turns``). The messages it wrote are its lasting record."""

    __tablename__ = "chat_turns"

    turn_id: Mapped[str] = mapped_column(Text, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        Text, ForeignKey("conversations.conversation_id", ondelete="CASCADE")
    )
    # The model chosen when it was queued; a later switch is for the next turn.
    model: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # The conversation's last message when it started: what it wrote comes after.
    start_seq: Mapped[int | None] = mapped_column(Integer)
    # Why it ended without an answer (a sentence of Beacon's or the endpoint's).
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Renewed by the worker that runs it; in the past, that worker is gone.
    lease_until: Mapped[datetime | None] = mapped_column(Timestamp)
    # The operator pressed Stop while it was running.
    cancel_requested_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_chat_turns_conversation", "conversation_id", "created_at"),
        # One turn at a time per conversation, and at most one waiting behind it.
        Index(
            "uq_chat_turns_queued",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'queued'"),
        ),
        Index(
            "uq_chat_turns_running",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        CheckConstraint(f"status IN {sql_in([s.value for s in TurnStatus])}", name="status"),
    )


class ChatTurnEvent(Base):
    """What a turn reported, numbered from 1 without gaps, so that a viewer
    can continue after the last one it saw. Removed a day after the turn."""

    __tablename__ = "chat_turn_events"

    turn_id: Mapped[str] = mapped_column(
        Text, ForeignKey("chat_turns.turn_id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (CheckConstraint(f"kind IN {sql_in(TURN_EVENT_KINDS)}", name="kind"),)


class Proposal(Base):
    """A write the model asked for (ADR-034): it runs only under its policy,
    or after a human's click, and every step is audited."""

    __tablename__ = "proposals"

    proposal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        Text, ForeignKey("conversations.conversation_id", ondelete="CASCADE")
    )
    # The assistant message whose tool call asked for it.
    message_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("messages.message_id", ondelete="CASCADE")
    )
    tool_call_id: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    # Validated by the action's payload model before the row exists.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_digest: Mapped[str] = mapped_column(Text)
    # The policy in force when it was proposed (after the floor and the
    # read-untrusted rule), shown on the card.
    policy: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # The turn that proposed it had read session text (fenced data).
    read_untrusted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    decided_by_kind: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(Timestamp)
    executed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        Index(
            "ix_proposals_pending",
            "status",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_proposals_conversation", "conversation_id", "created_at"),
        CheckConstraint(f"action IN {sql_in(ACTION_NAMES)}", name="action"),
        CheckConstraint(f"policy IN {sql_in([p.value for p in Policy])}", name="policy"),
        CheckConstraint(f"status IN {sql_in([s.value for s in ProposalStatus])}", name="status"),
        CheckConstraint(f"decided_by_kind IN {ACTOR_KINDS_SQL}", name="decided_by_kind"),
    )


class ActionPolicy(Base):
    """The policy of one action. No rows are seeded: a missing row means
    ``confirm`` (ADR-037)."""

    __tablename__ = "action_policies"

    action: Mapped[str] = mapped_column(Text, primary_key=True)
    policy: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_by: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(f"action IN {sql_in(ACTION_NAMES)}", name="action"),
        CheckConstraint(f"policy IN {sql_in([p.value for p in Policy])}", name="policy"),
        # The database's copy of ADR-037's hard floor, behind the API's and
        # the code's: even a row written by hand cannot make these `auto`.
        CheckConstraint(
            f"NOT (action IN {sql_in(FLOOR_NAMES)} AND policy = 'auto')", name="hard_floor"
        ),
    )


class AiRole(Base):
    """A job the AI does and the model that does it (Settings -> AI).

    The four built-in roles are seeded by the migration; the operator adds
    custom ones. ``model`` None means the role's default (see
    ``beacon.ai.roles``). Exactly one role is the orchestrator, the one whose
    model answers in the chat.
    """

    __tablename__ = "ai_roles"

    role_id: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    model: Mapped[str | None] = mapped_column(Text)
    builtin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    orchestrator: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        # At most one orchestrator, kept in the database too.
        Index(
            "uq_ai_roles_orchestrator",
            "orchestrator",
            unique=True,
            postgresql_where=text("orchestrator"),
        ),
    )


# The embedder's output size. Fixed: changing it means a migration and
# re-embedding everything (README: "Embeddings").
