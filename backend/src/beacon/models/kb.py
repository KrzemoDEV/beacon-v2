"""The knowledge-base link (PLAN-007): pages read, pages written, ADR requests."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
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
# awaiting_draft -> generating -> drafted (the operator reviews) -> pending
# (kb.create_adr) -> created | failed. With AI off a request starts pending.
KB_ADR_STATES = ["awaiting_draft", "generating", "drafted", "pending", "created", "failed"]
# What rendered the page: the operator's reviewed draft or the template alone.
KB_ADR_GENERATORS = ["model", "template"]
KB_ADR_DRAFT_STATUSES = ["generating", "done", "failed"]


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
    # When ``shared_body`` last changed (set, edited, cleared) or moved to
    # another project with its page: the cursor ``embed_enqueue`` scans by.
    # NULL until the page was ever shared.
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
    # The draft the operator published (``kb_adr_drafts.id``; no foreign key:
    # the drafts go with the request). NULL: not published from a draft.
    draft_id: Mapped[int | None] = mapped_column(BigInteger)
    # Set when the request goes ``pending``: how the page is rendered.
    generator: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("project_id", "ledger_seq"),
        CheckConstraint(f"state IN {sql_in(KB_ADR_STATES)}", name="state"),
        CheckConstraint(f"generator IN {sql_in(KB_ADR_GENERATORS)}", name="generator"),
    )


class KbAdrDraft(Base):
    """One generation of an ADR draft (decision #47): what a model wrote for
    a request, then the operator's edits. Earlier generations are kept;
    ``is_current`` marks the one the panel shows and Publish uses."""

    __tablename__ = "kb_adr_drafts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kb_adr_requests.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    # ``AdrDraftContent`` as JSON; NULL until the generation is done.
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The operator changed the content (a new generation asks to confirm).
    edited: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # ``AdrSource`` list: what the model was sent.
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # The pull request's head when the trail was read (the stale check).
    head_sha: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(Text)
    repo: Mapped[str | None] = mapped_column(Text)
    pull_number: Mapped[int | None] = mapped_column(Integer)
    # What the operator named in the Generate dialog, if anything.
    pull_hint: Mapped[int | None] = mapped_column(Integer)
    compare_hint: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    __table_args__ = (
        Index("ix_kb_adr_drafts_request", "request_id"),
        Index(
            "uq_kb_adr_drafts_generating",
            "request_id",
            unique=True,
            postgresql_where=text("status = 'generating'"),
        ),
        Index(
            "uq_kb_adr_drafts_current",
            "request_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        CheckConstraint(f"status IN {sql_in(KB_ADR_DRAFT_STATUSES)}", name="status"),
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
