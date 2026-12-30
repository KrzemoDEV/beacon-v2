"""Pull requests and their code review (docs/github.md)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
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
    BriefStatus,
    CommentAuthor,
    CommentSide,
    CommentState,
    Diff,
    FindingState,
    PrState,
    ReviewEvent,
    ReviewState,
    RunBrief,
    RunStatus,
    Severity,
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
    # Where a task's work goes when its base branch is not named. NULL: not read yet.
    default_branch: Mapped[str | None] = mapped_column(Text)
    # Why its pull requests are not read, in Beacon's words for the operator.
    error: Mapped[str | None] = mapped_column(Text)
    # When the sync last tried: the least recently read goes first.
    read_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Pull(Base):
    """A pull request on GitHub, as the GitHub App last saw it. The one
    record of it: a task points here (``tasks.pull_id``), and its reviews,
    comments and runs belong to it. Rows stay when it is closed or merged.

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
    # The summary of its checks (github.pulls.store_ci), with the head commit
    # and base branch they are of; None: not read yet.
    ci: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    ci_checked_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        UniqueConstraint("repo", "number", name="uq_pull_requests_repo_number"),
        # The list: one state, newest update first.
        Index("ix_pull_requests_state_updated", "state", "updated_at"),
        Index("ix_pull_requests_project_id", "project_id"),
        CheckConstraint(f"state IN {sql_in([s.value for s in PrState])}", name="state"),
    )

    @property
    def diff(self) -> Diff:
        return Diff(self.head_sha, self.base_branch)


def _pull_key() -> Mapped[str]:
    """The pull request a row belongs to; the row goes with it."""
    return mapped_column(Text, ForeignKey("pull_requests.pull_id", ondelete="CASCADE"))


class PullBrief(Base):
    """What the reviewer of one diff is told beforehand: the goal, the criteria,
    the rules and the questions (``reviews/brief.py``). Written once per head
    commit and base branch and shared by their runs."""

    __tablename__ = "pull_briefs"

    pull_id: Mapped[str] = mapped_column(
        Text, ForeignKey("pull_requests.pull_id", ondelete="CASCADE"), primary_key=True
    )
    commit_sha: Mapped[str] = mapped_column(Text, primary_key=True)
    base_branch: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    # ``reviews.brief.Brief``, once it is done: a model's words over other
    # people's text, shown as text.
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    # When this writing was asked for: one that is lost is given up from here.
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        CheckConstraint(f"status IN {sql_in([s.value for s in BriefStatus])}", name="status"),
    )


class ReviewRun(Base):
    """One reviewer over one diff: a model with the whole repository, on
    one of the operator's machines (docs/github.md). It reports findings; the
    operator decides."""

    __tablename__ = "review_runs"

    # A UUID: the machine names its files after it.
    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pull_id: Mapped[str] = _pull_key()
    # The head commit it reads, and the branch the changes go into.
    commit_sha: Mapped[str] = mapped_column(Text)
    # NULL for those from before migration 0051.
    base_branch: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    # RunBrief. NULL: a run of the review model that read file by file, from
    # before migration 0051: history only, its findings were not kept.
    brief: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    # Where it was sent, with which action, and when Beacon gives up on it.
    # Queued again after a refusal, it keeps the machine that refused.
    machine_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("machines.machine_id", ondelete="SET NULL")
    )
    action_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("agent_actions.action_id", ondelete="SET NULL")
    )
    deadline_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When a machine last had no room for it, or did not answer.
    refused_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # What the machine reported. The digest tells a repeated report from another.
    result_digest: Mapped[str | None] = mapped_column(Text)
    seconds: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    # {"input", "output", "cache_read", "cache_write"}; NULL: no model answered.
    tokens: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    tool_calls: Mapped[int | None] = mapped_column(Integer)
    blocked_calls: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    # When its machine fetched the bundle.
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        Index("ix_review_runs_pull_created", "pull_id", "created_at"),
        # The few that are not over: what the worker looks at every few seconds.
        Index(
            "ix_review_runs_open",
            "created_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        CheckConstraint(f"status IN {sql_in([s.value for s in RunStatus])}", name="status"),
        CheckConstraint(
            f"brief IS NULL OR brief IN {sql_in([b.value for b in RunBrief])}", name="brief"
        ),
    )

    @property
    def diff(self) -> Diff:
        return Diff(self.commit_sha, self.base_branch)


class ReviewFinding(Base):
    """One defect a run reports. A row of its own, not a comment: it may sit on
    a line outside the diff, where GitHub takes none. The title, the file and
    the failure are a model's words over untrusted code: shown as text."""

    __tablename__ = "review_findings"

    finding_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("review_runs.run_id", ondelete="CASCADE"), index=True
    )
    # Its place in the run's answer.
    position: Mapped[int] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    file: Mapped[str] = mapped_column(Text)
    # In the file as the run read it; 0: the whole file.
    line: Mapped[int] = mapped_column(Integer)
    # The input or state, what happens and what should happen.
    failure: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    # Why the operator dismissed it, and when.
    reason: Mapped[str | None] = mapped_column(Text)
    dismissed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The last review it was sent to GitHub with.
    review_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("code_reviews.review_id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint(f"severity IN {sql_in([s.value for s in Severity])}", name="severity"),
        CheckConstraint(f"state IN {sql_in([s.value for s in FindingState])}", name="state"),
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
    )
