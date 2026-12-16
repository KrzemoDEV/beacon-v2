"""Code review of a task's pull request (docs/github.md)."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.reviews import (
    MAX_FINDING_TITLE,
    CommentAuthor,
    CommentSide,
    CommentState,
    ReviewEvent,
    ReviewState,
    RunStatus,
    Verdict,
)
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in

# --- code review of a task's pull request (docs/github.md) ----------------------------


class ReviewRun(Base):
    """One review model's pass over a task's pull request. It only drafts
    comments; the operator decides what reaches GitHub."""

    __tablename__ = "review_runs"

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, ForeignKey("tasks.task_id", ondelete="CASCADE"))
    pr_number: Mapped[int] = mapped_column(Integer)
    # The head commit the model read: its drafts anchor to this commit.
    commit_sha: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # The model's overall verdict, as data (never markup).
    summary: Mapped[str | None] = mapped_column(Text)
    # Whether to merge, in the model's words (domain/reviews.py Verdict); set
    # by the last step. NULL: the run is open or failed, the model was not
    # called, or the run is older than the column.
    verdict: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    comment_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Progress: the run reviews one changed file per job, then the whole pull
    # request once. units_total is set when the run knows its files.
    units_total: Mapped[int | None] = mapped_column(Integer)
    units_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The run's step plan, stored by its first step: {"planned": [paths, in
    # the order of the steps], "skipped": [{"path", "reason"}]} (run_rows.Plan).
    # NULL until then, and for runs older than the column.
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Comments dropped because their quotes were not in the code, and drafts
    # the last step discarded as repeats: shown as numbers on the review page.
    unverified_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    repeat_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_review_runs_task_created", "task_id", "created_at"),
        CheckConstraint(f"status IN {sql_in([s.value for s in RunStatus])}", name="status"),
        CheckConstraint(
            f"verdict IS NULL OR verdict IN {sql_in([v.value for v in Verdict])}", name="verdict"
        ),
    )


class CodeReview(Base):
    """A review the operator submitted to GitHub through the App (or tried to)."""

    __tablename__ = "code_reviews"

    review_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, ForeignKey("tasks.task_id", ondelete="CASCADE"))
    pr_number: Mapped[int] = mapped_column(Integer)
    commit_sha: Mapped[str] = mapped_column(Text)
    event: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    # What GitHub answered: its review id and page, or why it refused.
    github_review_id: Mapped[int | None] = mapped_column(BigInteger)
    github_url: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    actor_kind: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    submitted_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_code_reviews_task_created", "task_id", "created_at"),
        # One submit in flight per task: a second one fails on this index.
        Index(
            "uq_code_reviews_one_pending",
            "task_id",
            unique=True,
            postgresql_where=text("state = 'pending'"),
        ),
        CheckConstraint(f"event IN {sql_in([e.value for e in ReviewEvent])}", name="event"),
        CheckConstraint(f"state IN {sql_in([s.value for s in ReviewState])}", name="state"),
        CheckConstraint(f"actor_kind IN {ACTOR_KINDS_SQL}", name="actor_kind"),
    )


class ReviewComment(Base):
    """One comment on a line of a task's pull request: a draft in Beacon
    until the operator submits it with a review."""

    __tablename__ = "review_comments"

    comment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, ForeignKey("tasks.task_id", ondelete="CASCADE"))
    pr_number: Mapped[int] = mapped_column(Integer)
    # The head commit the line numbers refer to.
    commit_sha: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    line: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    author_kind: Mapped[str] = mapped_column(Text)
    # The model run that drafted it (author_kind reviewer_model).
    run_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("review_runs.run_id", ondelete="SET NULL")
    )
    # The model's quote of the code the comment relies on (None for the
    # operator's drafts): what the comment was kept for.
    evidence: Mapped[str | None] = mapped_column(Text)
    # The review model's short name for its finding, one line (None for the
    # operator's drafts and for drafts from before titles: the API then names
    # a finding by the first sentence of its body).
    title: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    # The review it was submitted with.
    review_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("code_reviews.review_id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)
    submitted_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_review_comments_task_state", "task_id", "state"),
        CheckConstraint("line >= 1", name="line_positive"),
        CheckConstraint(f"side IN {sql_in([s.value for s in CommentSide])}", name="side"),
        CheckConstraint(
            f"author_kind IN {sql_in([a.value for a in CommentAuthor])}", name="author_kind"
        ),
        CheckConstraint(f"state IN {sql_in([s.value for s in CommentState])}", name="state"),
        CheckConstraint(
            f"title IS NULL OR char_length(title) BETWEEN 1 AND {MAX_FINDING_TITLE}",
            name="title_length",
        ),
    )
