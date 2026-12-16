"""Projects, the repositories linked to them, and remotes seen but not linked."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.status import MAX_STALE_AFTER_SECONDS, MIN_STALE_AFTER_SECONDS
from beacon.models.base import Timestamp


class Project(Base):
    """A unit of work that sessions belong to, found through its git remotes."""

    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(Text, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    # Where this project's pages live in an external knowledge base, if any.
    kb_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    archived_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # How long this project's sessions may stay quiet before they count as
    # stale (and their task leases run out). NULL: the server default,
    # BEACON_STALE_AFTER_SECONDS.
    stale_after_seconds: Mapped[int | None] = mapped_column(Integer)
    # What the review model is told to check a pull request against (it sees
    # nothing else of the task). NULL: Beacon's built-in guidelines.
    review_guidelines: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'", name="slug_format"),
        CheckConstraint(
            f"stale_after_seconds BETWEEN {MIN_STALE_AFTER_SECONDS} AND {MAX_STALE_AFTER_SECONDS}",
            name="stale_after_range",
        ),
        # Two projects never share a KB space. Partial: any number of
        # projects may have no kb_path (NULL), which a plain unique
        # constraint would allow too, but this states the intent.
        Index(
            "projects_kb_path_uq",
            "kb_path",
            unique=True,
            postgresql_where=text("kb_path IS NOT NULL"),
        ),
    )


class ProjectRepo(Base):
    """One repository (normalised remote URL) mapped to the project it belongs to."""

    __tablename__ = "project_repos"

    # The primary key, so a repository belongs to at most one project.
    remote_url_normalized: Mapped[str] = mapped_column(Text, primary_key=True)
    project_id: Mapped[str] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="CASCADE"), index=True
    )
    added_at: Mapped[datetime] = mapped_column(Timestamp)


class SeenRemote(Base):
    """A repository (normalised remote URL) that sent events while no project
    owned it: what the panel lists as "unassigned".

    Beacon keeps only the sessions that belong to a project, so this is all it
    remembers of the rest: enough to offer the repository to a project, not a
    session, an event or a message. Rows stay when a project takes the repo
    over (the listing hides owned repos), so a repo that is removed again shows
    up with its history.
    """

    __tablename__ = "seen_remotes"

    remote_url_normalized: Mapped[str] = mapped_column(Text, primary_key=True)
    first_seen_at: Mapped[datetime] = mapped_column(Timestamp)
    # Beacon's clock, like sessions.last_event_received_at.
    last_seen_at: Mapped[datetime] = mapped_column(Timestamp)
    # Events received, not distinct ones: a retried POST of an event that was
    # never stored cannot be told apart from a new one.
    event_count: Mapped[int] = mapped_column(BigInteger)
    # Where the newest event was checked out, as an example for the panel.
    example_cwd: Mapped[str | None] = mapped_column(Text)
