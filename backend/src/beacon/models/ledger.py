"""The agent ledger: the append-only log, its compacted view and its
bookkeeping tables."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in

# --- the agent ledger ----------------------------------------------------------
#
# The log tables are partitioned: `ledger` and `ledger_current` by project
# (LIST), `ephemeral` by day (RANGE). Only the parents are models; their
# partitions are created at runtime by beacon/ledger/partitions.py and are
# invisible here (beacon/partitions.py tells Alembic to ignore them).

LEDGER_TYPES = [
    "finding",
    "decision",
    "convention",
    "question",
    "answer",
    "status",
    "handoff",
    "checkpoint",
    "retraction",
]
LEDGER_STATUSES = ["proposed", "accepted", "rejected", "superseded"]
# `private` is for the panel alone: no agent, model, embedding, checkpoint or
# KB page ever reads it (ledger/queries.py).
LEDGER_VISIBILITIES = ["shared", "private"]
LEDGER_TRUSTS = ["human", "reviewed", "agent", "system", "kb"]
LEDGER_CONFIDENCES = ["low", "medium", "high"]

# Postgres computes this column on every insert: the words of the summary
# and of every text part of the body. 'simple' = no language-specific
# stemming, because entries mix English, Polish and code.
LEDGER_SEARCH_SQL = (
    "to_tsvector('simple'::regconfig, summary || ' ' || "
    "coalesce(jsonb_path_query_array(body, '$[*].text')::text, ''))"
)


def _entry_checks() -> tuple[CheckConstraint, ...]:
    """The CHECKs `ledger` and `ephemeral` share. The naming convention adds
    the table name, so each table gets its own ck_<table>_<name>."""
    return (
        CheckConstraint(f"type IN {sql_in(LEDGER_TYPES)}", name="type"),
        CheckConstraint(f"status IS NULL OR status IN {sql_in(LEDGER_STATUSES)}", name="status"),
        # Decisions and conventions carry a subject and a status; nothing
        # else has a status.
        CheckConstraint(
            "CASE WHEN type IN ('decision', 'convention') "
            "THEN status IS NOT NULL AND subject IS NOT NULL ELSE status IS NULL END",
            name="status_for_decisions",
        ),
        CheckConstraint(
            "char_length(summary) BETWEEN 1 AND 200 AND summary !~ '[\\r\\n]'", name="summary"
        ),
        CheckConstraint(f"visibility IN {sql_in(LEDGER_VISIBILITIES)}", name="visibility"),
        CheckConstraint(f"trust IN {sql_in(LEDGER_TRUSTS)}", name="trust"),
        CheckConstraint(
            f"confidence IS NULL OR confidence IN {sql_in(LEDGER_CONFIDENCES)}", name="confidence"
        ),
        CheckConstraint(f"actor_kind IN {ACTOR_KINDS_SQL}", name="actor_kind"),
    )


class LedgerCounter(Base):
    """The next ``seq`` of one project's ledger, and its partition number.

    A row of its own rather than a column on ``projects``, so the row lock
    every append takes never blocks an edit of the project. Taking that lock
    first is what makes ``seq`` gap-free and commit-ordered. The row exists
    exactly when the project's partitions do.
    """

    __tablename__ = "ledger_counters"

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True
    )
    next_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    # Used in partition names (ledger_p_<n>), so DDL never puts text a user
    # chose into an identifier.
    partition_no: Mapped[int] = mapped_column(Integer, Identity(), unique=True)

    __table_args__ = (CheckConstraint("next_seq >= 1", name="next_seq_positive"),)


class _EntryColumns:
    """The columns of one ledger entry, shared by ``ledger`` and ``ephemeral``.

    A *mixin*: a plain class whose ``mapped_column`` attributes SQLAlchemy
    copies into each model that inherits from it, so the two tables cannot
    drift apart column by column.
    """

    # Envelope (client content, validated by beacon/ledger/schema.py).
    project_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    # ULID chosen by the client: what makes a retried append harmless.
    id: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    body: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Relations to other entries, by id.
    refs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    supersedes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    answers: Mapped[str | None] = mapped_column(Text)
    derived_from: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    covers_until_seq: Mapped[int | None] = mapped_column(BigInteger)
    # Epistemics.
    confidence: Mapped[str | None] = mapped_column(Text)
    valid_from: Mapped[datetime | None] = mapped_column(Timestamp)
    valid_until: Mapped[datetime | None] = mapped_column(Timestamp)
    git_repo: Mapped[str | None] = mapped_column(Text)
    git_branch: Mapped[str | None] = mapped_column(Text)
    git_commit: Mapped[str | None] = mapped_column(Text)
    # Stamped by the server from the principal; never taken from the client
    # (visibility is the client's choice, checked against a closed list).
    visibility: Mapped[str] = mapped_column(Text)
    trust: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    actor_kind: Mapped[str] = mapped_column(Text)
    machine_id: Mapped[str | None] = mapped_column(Text)
    machine: Mapped[str | None] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(Text)
    # The session's tool (claude-code, codex, local-llm, ...).
    agent: Mapped[str | None] = mapped_column(Text)
    # Whatever the client said its model was; rendered as "client-reported".
    model: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(Timestamp)


class LedgerEntry(_EntryColumns, Base):
    """One entry of a project's permanent log. Append-only (a trigger in the
    migration rejects UPDATE and DELETE).

    There is no foreign key to ``sessions``: provenance must outlive any
    cleanup of old sessions.
    """

    __tablename__ = "ledger"

    # RESTRICT: a project row cannot vanish under its partitions; deleting a
    # project drops them first (beacon/ledger/partitions.py).
    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True
    )
    search: Mapped[str] = mapped_column(TSVECTOR, Computed(LEDGER_SEARCH_SQL, persisted=True))

    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_ledger_project_id"),
        Index(
            "ix_ledger_subject",
            "project_id",
            "subject",
            text("seq DESC"),
            postgresql_where=text("subject IS NOT NULL"),
        ),
        Index(
            "ix_ledger_questions", "project_id", "seq", postgresql_where=text("type = 'question'")
        ),
        Index(
            "ix_ledger_answers",
            "project_id",
            "answers",
            postgresql_where=text("answers IS NOT NULL"),
        ),
        Index("ix_ledger_session", "project_id", "session_id", "seq"),
        Index("ix_ledger_search", "search", postgresql_using="gin"),
        *_entry_checks(),
        {"postgresql_partition_by": "LIST (project_id)"},
    )


class EphemeralEntry(_EntryColumns, Base):
    """A short-lived entry (``status``), visible for ``BEACON_LEDGER_STATUS_TTL_DAYS``.

    Partitioned by day: expiry is ``DROP TABLE`` of a whole day, which frees
    the space at once, instead of a DELETE that leaves the table file full.
    Same counter as ``ledger``, so one cursor covers both. Append-only too.
    """

    __tablename__ = "ephemeral"

    recorded_at: Mapped[datetime] = mapped_column(Timestamp, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_ephemeral_id", "project_id", "id"),
        Index("ix_ephemeral_recent", "project_id", text("recorded_at DESC")),
        Index("ix_ephemeral_session", "project_id", "session_id", "seq"),
        *_entry_checks(),
        {"postgresql_partition_by": "RANGE (recorded_at)"},
    )


class LedgerCurrent(Base):
    """The compacted view: per subject, the latest entry, the accepted one
    and the pending proposal. Upserted in the append transaction (Kafka's
    compacted topic, kept as a table so reading it is one index lookup)."""

    __tablename__ = "ledger_current"

    project_id: Mapped[str] = mapped_column(Text, primary_key=True)
    subject: Mapped[str] = mapped_column(Text, primary_key=True)
    latest_seq: Mapped[int] = mapped_column(BigInteger)
    latest_type: Mapped[str] = mapped_column(Text)
    # Set only by a human acceptance.
    accepted_seq: Mapped[int | None] = mapped_column(BigInteger)
    accepted_entry_id: Mapped[str | None] = mapped_column(Text)
    # An agent's proposal waiting in the review queue.
    pending_seq: Mapped[int | None] = mapped_column(BigInteger)
    # Where the accepted decision lives in the knowledge base (the KB link).
    kb_ref: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        Index(
            "ix_ledger_current_pending",
            "project_id",
            postgresql_where=text("pending_seq IS NOT NULL"),
        ),
        {"postgresql_partition_by": "LIST (project_id)"},
    )


class LedgerCursor(Base):
    """How far one reader has read a project's ledger.

    ``consumer_id`` is ``session:<id>`` or ``participant:<machine>/<tool>``
    (a machine-and-tool pair remembers its place across sessions).
    """

    __tablename__ = "ledger_cursors"

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE"), primary_key=True
    )
    consumer_id: Mapped[str] = mapped_column(Text, primary_key=True)
    last_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    # When this session got its one "log what you found" nudge on Stop.
    nudged_at: Mapped[datetime | None] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)


class LedgerRetracted(Base):
    """Entries a retraction withdrew. Mutable state beside the append-only
    log: the retraction itself is a ledger entry; this row makes "is it
    retracted?" one index lookup."""

    __tablename__ = "ledger_retracted"

    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE"), primary_key=True
    )
    entry_id: Mapped[str] = mapped_column(Text, primary_key=True)
    retraction_seq: Mapped[int] = mapped_column(BigInteger)
    by_actor_kind: Mapped[str] = mapped_column(Text)

    __table_args__ = (CheckConstraint(f"by_actor_kind IN {ACTOR_KINDS_SQL}", name="by_actor_kind"),)


class LedgerQuarantine(Base):
    """A source whose entries are hidden from every agent-facing read.

    The entries stay stored (the panel shows them with a badge); lifting the
    quarantine shows them again. ``project_id`` None means every project.
    """

    __tablename__ = "ledger_quarantine"

    quarantine_id: Mapped[str] = mapped_column(Text, primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE")
    )
    # "machine" (source_id = machine_id) or "session" (source_id = session_id).
    source_kind: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    lifted_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        # One live quarantine per source and scope. NULLS NOT DISTINCT: two
        # "all projects" rows (project_id NULL) count as duplicates too.
        Index(
            "uq_ledger_quarantine_live",
            "project_id",
            "source_kind",
            "source_id",
            unique=True,
            postgresql_where=text("lifted_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("source_kind IN ('machine', 'session')", name="source_kind"),
    )
