"""Pull requests and their code review (docs/github.md)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.reviews import (
    MAX_FINDING_TITLE,
    CommentAuthor,
    CommentSide,
    CommentState,
    PrState,
    ReviewEvent,
    ReviewState,
    RunStatus,
    Verdict,
)
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in


class GitHubRepo(Base):
    """A repository Beacon knows on GitHub, as the last sync found it: every one
    the GitHub App's installation sees, and those of a project, a task or a
    stored pull request that it does not (not any more, or under an old name)."""

    __tablename__ = "github_repos"

    # A normalised remote (domain/remotes.py), as in project_repos.
    repo: Mapped[str] = mapped_column(Text, primary_key=True)
    # GitHub's id, which outlives a rename or a transfer: two rows with one id
    # are two names of one repository. NULL: the App never saw it.
    github_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    # The installation sees it under this name.
    installed: Mapped[bool] = mapped_column(Boolean)
    # Why its pull requests are not read, in Beacon's words for the operator.
    error: Mapped[str | None] = mapped_column(Text)
    # When the sync last tried: the least recently read goes first.
    read_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Pull(Base):
    """A pull request on GitHub, as the GitHub App last saw it. The one
    record of it: a task points here (``tasks.pull_id``), and its reviews,
    comments and model runs belong to it. Rows stay when it is closed or merged.

    The title, the author's name and the branch names are other people's text."""

    __tablename__ = "pull_requests"

    # Beacon's own id, the one in the panel's addresses.
    pull_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # A normalised remote (domain/remotes.py), and GitHub's number in it. A
    # name that starts with ``UNKNOWN_REPO`` stands for a repository Beacon
    # cannot name (domain/reviews.py).
    repo: Mapped[str] = mapped_column(Text)
    number: Mapped[int] = mapped_column(Integer)
    # The project that owns the repository (project_repos); None: no project.
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(Text)
    # The author's GitHub login; None: a deleted account, or not read yet (a
    # row that came from a task before pull requests had their own table).
    author: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    draft: Mapped[bool] = mapped_column(Boolean)
    # The head branch is another repository's: whoever owns it chose its name,
    # so it never links the pull request to a task.
    from_fork: Mapped[bool] = mapped_column(Boolean)
    base_branch: Mapped[str] = mapped_column(Text)
    head_branch: Mapped[str] = mapped_column(Text)
    head_sha: Mapped[str] = mapped_column(Text)
    # GitHub's times.
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)
    merged_at: Mapped[datetime | None] = mapped_column(Timestamp)
    closed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When Beacon last read it.
    checked_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        UniqueConstraint("repo", "number", name="uq_pull_requests_repo_number"),
        # The list: one state, newest update first.
        Index("ix_pull_requests_state_updated", "state", "updated_at"),
        Index("ix_pull_requests_project_id", "project_id"),
        CheckConstraint(f"state IN {sql_in([s.value for s in PrState])}", name="state"),
    )


def _pull_key() -> Mapped[str]:
    """The pull request a row belongs to; the row goes with it."""
    return mapped_column(Text, ForeignKey("pull_requests.pull_id", ondelete="CASCADE"))


class ReviewRun(Base):
    """One review model's pass over a pull request. It only drafts
    comments; the operator decides what reaches GitHub."""

    __tablename__ = "review_runs"

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pull_id: Mapped[str] = _pull_key()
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
        Index("ix_review_runs_pull_created", "pull_id", "created_at"),
        CheckConstraint(f"status IN {sql_in([s.value for s in RunStatus])}", name="status"),
        CheckConstraint(
            f"verdict IS NULL OR verdict IN {sql_in([v.value for v in Verdict])}", name="verdict"
        ),
    )


class CodeReview(Base):
    """A review the operator submitted to GitHub through the App (or tried to)."""

    __tablename__ = "code_reviews"

    review_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pull_id: Mapped[str] = _pull_key()
    commit_sha: Mapped[str] = mapped_column(Text)
    # The branch the pull request was to go into: another one is another diff.
    # NULL for reviews from before it was kept; such an approval merges nothing.
    base_branch: Mapped[str | None] = mapped_column(Text)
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
        Index("ix_code_reviews_pull_created", "pull_id", "created_at"),
        # One submit in flight per pull request: a second one fails on this index.
        Index(
            "uq_code_reviews_one_pending",
            "pull_id",
            unique=True,
            postgresql_where=text("state = 'pending'"),
        ),
        CheckConstraint(f"event IN {sql_in([e.value for e in ReviewEvent])}", name="event"),
        CheckConstraint(f"state IN {sql_in([s.value for s in ReviewState])}", name="state"),
        CheckConstraint(f"actor_kind IN {ACTOR_KINDS_SQL}", name="actor_kind"),
    )


class ReviewComment(Base):
    """One comment on a line of a pull request: a draft in Beacon
    until the operator submits it with a review."""

    __tablename__ = "review_comments"

    comment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pull_id: Mapped[str] = _pull_key()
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
        Index("ix_review_comments_pull_state", "pull_id", "state"),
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
