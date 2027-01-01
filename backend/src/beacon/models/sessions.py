"""Coding-agent sessions, their hook events, and the machines that report them."""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.status import TURN_KINDS, SessionStatus, TurnKind
from beacon.models.base import Timestamp, session_status, sql_in


class AgentSession(Base):
    """One coding-agent session (one Claude Code conversation) on one machine.

    Named AgentSession, not Session, because SQLAlchemy's own ``Session`` is
    imported in the same modules and the two would be easy to confuse.
    """

    __tablename__ = "sessions"

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    machine: Mapped[str] = mapped_column(Text)
    tool: Mapped[str] = mapped_column(Text)
    project: Mapped[str | None] = mapped_column(Text)
    cwd: Mapped[str | None] = mapped_column(Text)
    status: Mapped[SessionStatus] = mapped_column(session_status)
    # The newest event's message ("Waiting for permission to use Bash", ...).
    last_message: Mapped[str | None] = mapped_column(Text)
    # The newest *turn*: a prompt (UserPromptSubmit) or a final answer (Stop)
    # with a message. Tool events change last_message but never these three,
    # so the monitor can show what the session is doing, not its last Bash call.
    last_turn_kind: Mapped[TurnKind | None] = mapped_column(Text)
    last_turn_message: Mapped[str | None] = mapped_column(Text)
    # The turn event's own (reporter) timestamp, clamped like last_event_at
    # (MAX_CLOCK_SKEW): orders late retries.
    last_turn_at: Mapped[datetime | None] = mapped_column(Timestamp)
    first_seen_at: Mapped[datetime] = mapped_column(Timestamp)
    # The reporter's clock: orders events from one machine.
    last_event_at: Mapped[datetime] = mapped_column(Timestamp)
    # Beacon's clock: drives staleness, immune to a machine's clock skew.
    last_event_received_at: Mapped[datetime] = mapped_column(Timestamp)
    # Beacon's clock too: when the newest event that said something new was received
    # (``is_alerting``).
    news_at: Mapped[datetime] = mapped_column(Timestamp)
    # Set by "acknowledge"; silences the alert until the session says something new.
    acked_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When Beacon answered this session's Stop, until its next event shows that it went on
    # (``CONTINUES_WITHIN``).
    continued_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Tells the two kinds of ``error`` apart: True when it ended the turn (StopFailure), False
    # when a tool call failed and the turn goes on.
    turn_failed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Resolved from the git remote through project_repos. Ingest creates a
    # session only when this is set; it is None afterwards only if the repo
    # was removed from the project or the project deleted (the session stays).
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    # Normalised form only (github.com/owner/repo). The raw URL can carry a
    # token, so it is never stored.
    git_remote: Mapped[str | None] = mapped_column(Text)
    git_branch: Mapped[str | None] = mapped_column(Text)
    git_head: Mapped[str | None] = mapped_column(Text)
    # Set by "archive" (a human, or the session archive sweep after
    # ``session_archive_after_days`` of silence): the session leaves the live
    # lists and counts. Cleared by "unarchive" and by any new event.
    archived_at: Mapped[datetime | None] = mapped_column(Timestamp)
    archived_by: Mapped[str | None] = mapped_column(Text)
    # Where the session runs on its machine, as its newest event said: the
    # agent process id (claude or omp) and the tmux pane. What the machine
    # agent's ``kill_session`` aims at for a session a human started.
    # When the newest event was a PreToolUse (Beacon's clock); NULL once any
    # other event follows. A tool call in flight keeps a silent session live
    # (``domain.status.quiet_deadline``).
    tool_call_since: Mapped[datetime | None] = mapped_column(Timestamp)
    pid: Mapped[int | None] = mapped_column(Integer)
    tmux_target: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            f"last_turn_kind IS NULL OR last_turn_kind IN {sql_in(list(TURN_KINDS))}",
            name="last_turn_kind",
        ),
        Index("ix_sessions_last_event_received_at", "last_event_received_at"),
        Index("ix_sessions_project_id", "project_id"),
        Index(
            "ix_sessions_unassigned_remote",
            "git_remote",
            postgresql_where=text("project_id IS NULL"),
        ),
        # The lists and counts read live sessions only.
        Index(
            "ix_sessions_live_last_event_received_at",
            "last_event_received_at",
            postgresql_where=text("archived_at IS NULL"),
        ),
    )


class Event(Base):
    """One hook firing, as the reporter sent it. Append-only."""

    __tablename__ = "events"

    # Chosen by the reporter (a UUID). Being the primary key is what makes a
    # retried POST harmless: the second insert conflicts and is skipped.
    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sessions.session_id", ondelete="CASCADE")
    )
    machine: Mapped[str] = mapped_column(Text)
    tool: Mapped[str] = mapped_column(Text)
    hook_event_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[SessionStatus] = mapped_column(session_status)
    message: Mapped[str | None] = mapped_column(Text)
    # The `ask` form a Notification waits on, as data (``ingest.question``), redacted.
    question_form: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    permission_mode: Mapped[str | None] = mapped_column(Text)
    event_at: Mapped[datetime] = mapped_column(Timestamp)
    received_at: Mapped[datetime] = mapped_column(Timestamp)
    # Optional context, only sent by machines that opted in. JSONB because it
    # is written and read with its event and never queried across rows.
    tmux: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    transcript: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # One line of what the tool returned (PostToolUse / PostToolUseFailure), from
    # machines that opted in with BEACON_TOOL_RESULTS=1. Untrusted text, clipped,
    # and dropped at ingest when the secret scan finds anything in it.
    result: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_events_session_id_received_at", "session_id", "received_at"),)


class Machine(Base):
    """A machine enrolled through the panel, with its own reporter token."""

    __tablename__ = "machines"

    machine_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # The name events must carry in their `machine` field.
    name: Mapped[str] = mapped_column(Text)
    hostname: Mapped[str | None] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    enrolled_at: Mapped[datetime] = mapped_column(Timestamp)
    last_seen_at: Mapped[datetime | None] = mapped_column(Timestamp)
    revoked_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The machine agent may act on this machine (PLAN-009). Off until a
    # human turns it on in the panel: an enrolled machine only reports.
    agent_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # When an agent was last refused because the switch above is off; cleared
    # when the switch changes. Lets the panel say that one is waiting.
    agent_refused_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The agent's own credential, apart from the reporter's token above; NULL
    # until the operator issues one. Re-enrolling moves it to the new row.
    agent_token_hash: Mapped[str | None] = mapped_column(Text, unique=True)
    agent_token_issued_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # What the reporter says the machine runs ("macOS 15.1", "arm64"): sent at
    # enrollment and with each SessionStart, cleaned and length-capped on the way in.
    os: Mapped[str | None] = mapped_column(Text)
    arch: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # One live machine per name; revoked ones keep their name for history.
        # A "partial" index: it only covers rows matching the WHERE.
        Index(
            "uq_machines_live_name",
            "name",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class Enrollment(Base):
    """A single-use invitation for one new machine."""

    __tablename__ = "enrollments"

    enrollment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    used_at: Mapped[datetime | None] = mapped_column(Timestamp)
    machine_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("machines.machine_id", ondelete="SET NULL")
    )
