"""The knowledge-base link (PLAN-007): pages read, pages written, ADR requests."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.models.base import Timestamp, sql_in

# --- the knowledge-base link (PLAN-007) ---------------------------------------------

KB_PAGE_KINDS = ["adr", "canonical", "other"]
KB_WRITE_KINDS = ["digest", "daily_log"]
KB_WRITE_STATES = ["ok", "conflict", "detached", "frozen", "error"]
# Why a Beacon page is in conflict: someone else edited it, or deleted it.
KB_CONFLICT_REASONS = ["edited", "deleted"]
KB_ADR_STATES = ["pending", "created", "failed"]


class KbPage(Base):
    """One page of the knowledge base, as the poller last saw it.

    Pages under a linked project's ``kb_path`` are read and carry a title,
    front matter and status; every other page is listing metadata only.
    """

    __tablename__ = "kb_pages"

    # The page name without ".md".
    path: Mapped[str] = mapped_column(Text, primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(Text)
    # YAML front matter made JSON-safe (dates become ISO strings).
    front_matter: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    kind: Mapped[str] = mapped_column(Text, server_default=text("'other'"))
    adr_number: Mapped[int | None] = mapped_column(Integer)
    # Lower-case: accepted, superseded, rejected, proposed...
    status: Mapped[str | None] = mapped_column(Text)
    # The KB's lastModified (milliseconds). Compared for equality only.
    last_modified: Mapped[int] = mapped_column(BigInteger)
    size: Mapped[int] = mapped_column(Integer)
    # NULL: the body was never read (the page is not in a linked project).
    content_sha256: Mapped[str | None] = mapped_column(Text)
    seen_at: Mapped[datetime] = mapped_column(Timestamp)
    # The text of a page its owner marked ``visibility: shared``, which may go
    # to a hosted model, cut to what ``kb/share.py`` allows. NULL for every
    # other page: the rest of the KB's text is never kept.
    shared_body: Mapped[str | None] = mapped_column(Text)
    # When ``shared_body`` last changed (set, edited, cleared): the cursor
    # ``embed_enqueue`` scans by. NULL until the page was ever shared.
    share_updated_at: Mapped[datetime | None] = mapped_column(Timestamp)
    deleted_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_kb_pages_project_kind", "project_id", "kind"),
        Index("ix_kb_pages_project_adr", "project_id", "adr_number"),
        Index(
            "ix_kb_pages_share_updated",
            "share_updated_at",
            postgresql_where=text("share_updated_at IS NOT NULL"),
        ),
        CheckConstraint(f"kind IN {sql_in(KB_PAGE_KINDS)}", name="kind"),
    )


class KbWrite(Base):
    """A page Beacon owns in the KB (``<kb_path>/80-Agents/...``) and the
    baseline its write guard compares against."""

    __tablename__ = "kb_writes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    path: Mapped[str] = mapped_column(Text, unique=True)
    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(Text)
    # The day a daily log page covers.
    day: Mapped[date | None] = mapped_column(Date)
    # X-Last-Modified read back after Beacon's last write. NULL: Beacon
    # expects no page there (it never wrote one, or it was resolved so).
    recorded_last_modified: Mapped[int | None] = mapped_column(BigInteger)
    content_sha256: Mapped[str | None] = mapped_column(Text)
    # SHA-256 of the text Beacon is sending to the KB, committed before the
    # request. Set means the write is unconfirmed: the page may already hold
    # these bytes although no baseline was recorded. Cleared with the baseline.
    attempt_sha256: Mapped[str | None] = mapped_column(Text)
    written_at: Mapped[datetime | None] = mapped_column(Timestamp)
    state: Mapped[str] = mapped_column(Text, server_default=text("'ok'"))
    conflict_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Set while ``state`` is ``conflict`` (one of KB_CONFLICT_REASONS).
    conflict_reason: Mapped[str | None] = mapped_column(Text)
    # When ``state`` last changed (created, conflict, error, detached, resumed...).
    state_changed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    last_error: Mapped[str | None] = mapped_column(Text)
    # Entries left out of the last render because they looked like secrets.
    withheld_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # ``private`` ledger entries the last render left out. A count only: the
    # page and this table never hold their text or ids.
    private_left_out: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    __table_args__ = (
        CheckConstraint(f"kind IN {sql_in(KB_WRITE_KINDS)}", name="kind"),
        CheckConstraint(f"state IN {sql_in(KB_WRITE_STATES)}", name="state"),
        CheckConstraint(
            f"conflict_reason IN {sql_in(KB_CONFLICT_REASONS)}", name="conflict_reason"
        ),
    )


class KbAdrRequest(Base):
    """An ADR page to create for an accepted decision. Unique per decision,
    which makes acceptance idempotent; Beacon never edits the page after."""

    __tablename__ = "kb_adr_requests"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE")
    )
    # The accepted entry (the human's copy of the proposal).
    ledger_seq: Mapped[int] = mapped_column(BigInteger)
    entry_id: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    adr_number: Mapped[int | None] = mapped_column(Integer)
    kb_ref: Mapped[str | None] = mapped_column(Text)
    # The accepted entry this decision replaced (the one in force when it was
    # accepted, not retracted), recorded at acceptance: the job runs after the
    # accepted slot moved on. NULL: it replaced nothing.
    supersedes_entry_id: Mapped[str | None] = mapped_column(Text)
    # That entry's ADR page as the new page names it, looked up when the page
    # is created (its own request may still have been pending at acceptance).
    supersedes_ref: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    done_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        UniqueConstraint("project_id", "ledger_seq"),
        CheckConstraint(f"state IN {sql_in(KB_ADR_STATES)}", name="state"),
    )


class KbSyncState(Base):
    """How the last KB poll went: one row, overwritten."""

    __tablename__ = "kb_sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    last_poll_at: Mapped[datetime | None] = mapped_column(Timestamp)
    last_ok_at: Mapped[datetime | None] = mapped_column(Timestamp)
    last_error: Mapped[str | None] = mapped_column(Text)
    pages_total: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    pages_indexed: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)
