"""The Board: tasks, leases (assignments), directives, tool grants and
execution specs."""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.directives import DirectiveKind
from beacon.domain.tasks import AssignmentOutcome, TaskStartOutcome, TaskStatus
from beacon.models.base import ACTOR_KINDS_SQL, Timestamp, sql_in, task_status
from beacon.specs.content import OPEN_STATUSES, SpecStatus
from beacon.specs.tiers import COMPLEXITIES, MODEL_TIERS

# --- the Board (tasks, leases, directives, tool grants) -----------------------


class Task(Base):
    """A piece of work on the board, waiting for or held by a session."""

    __tablename__ = "tasks"

    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    # At most 6,000 characters, so a framed brief fits Claude Code's
    # 10,000-character context budget.
    brief: Mapped[str] = mapped_column(Text)
    # Only sessions of this project may take the task (None: any project).
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    # Only sessions on this machine (its name, as in sessions.machine).
    machine: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TaskStatus] = mapped_column(task_status)
    priority: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    acceptance: Mapped[str | None] = mapped_column(Text)
    # The ticks of the acceptance criteria (domain/criteria.py): a list of
    # {n, text_sha, session_at, session_id, owner_at}, one per criterion
    # the session or the owner ticked. Always replaced, never edited in place.
    acceptance_checks: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    # How many times the task was assigned (an undelivered brief is refunded).
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=text("3"))
    # The tool allowlist: a sorted list of exact tool names, or None. [] and
    # None differ: [] means someone decided to grant nothing.
    permitted_tools: Mapped[list[str] | None] = mapped_column(JSONB)
    result: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)
    created_by_kind: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[str] = mapped_column(Text)
    # The task a session held when it filed this one (None: it held none, a
    # person or the orchestrator made it, or that task was deleted).
    origin_task_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("tasks.task_id", ondelete="SET NULL")
    )
    # The code-review flow (docs/github.md), for a task of a project with a
    # repository: the repository (a normalised remote, one of the project's),
    # the branch the work starts from, and the branch Beacon names for it
    # (beacon/<task_id>). All three or none.
    repo: Mapped[str | None] = mapped_column(Text)
    base_branch: Mapped[str | None] = mapped_column(Text)
    work_branch: Mapped[str | None] = mapped_column(Text)
    # The pull request of work_branch (models/reviews.py Pull).
    pull_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("pull_requests.pull_id", ondelete="SET NULL")
    )
    # When GitHub was last asked for the branch's pull request: the sync asks
    # for the least recently searched tasks first.
    pull_searched_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        # The board's order: best work first, then FIFO.
        Index("ix_tasks_board", "status", text("priority DESC"), "created_at"),
        # A project's tasks: the project page and its Knowledge tab's counts.
        Index("ix_tasks_project_id", "project_id"),
        # The tasks filed from a task.
        Index("ix_tasks_origin_task_id", "origin_task_id"),
        # A pull request is one task's at most: its branch names the task.
        Index("uq_tasks_pull_id", "pull_id", unique=True),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
        CheckConstraint(f"created_by_kind IN {ACTOR_KINDS_SQL}", name="created_by_kind"),
        CheckConstraint(
            "(repo IS NULL AND base_branch IS NULL AND work_branch IS NULL)"
            " OR (repo IS NOT NULL AND base_branch IS NOT NULL AND work_branch IS NOT NULL)",
            name="branch_fields_together",
        ),
    )


class TaskDependency(Base):
    """``task_id`` waits for ``depends_on``: it is assigned only when that
    task is done. A task may wait for several (board/dependencies.py)."""

    __tablename__ = "task_dependencies"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.task_id", ondelete="CASCADE"), primary_key=True
    )
    # RESTRICT: a task others depend on cannot disappear under them.
    depends_on: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.task_id", ondelete="RESTRICT"), primary_key=True
    )

    __table_args__ = (
        # What waits for a task: its page, and the check before a delete.
        Index("ix_task_dependencies_depends_on", "depends_on"),
        CheckConstraint("task_id <> depends_on", name="not_on_itself"),
    )


class Assignment(Base):
    """One attempt: a task leased to one session. ``released_at IS NULL``
    is what "live" means.

    There is no stored lease expiry: it is computed as
    ``greatest(claimed_at, session.last_event_received_at) + stale_after``
    (the session's project's threshold, else the server default), so a
    session that keeps reporting keeps its lease.
    """

    __tablename__ = "assignments"

    assignment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, ForeignKey("tasks.task_id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sessions.session_id", ondelete="CASCADE")
    )
    machine: Mapped[str] = mapped_column(Text)
    claimed_at: Mapped[datetime] = mapped_column(Timestamp)
    # When the brief reached the session (None while it is pending, and
    # always None when directives are switched off).
    delivered_at: Mapped[datetime | None] = mapped_column(Timestamp)
    released_at: Mapped[datetime | None] = mapped_column(Timestamp)
    outcome: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_assignments_task_id", "task_id"),
        # At most one live lease per task, and at most one live task per
        # session: the database enforces both, so two concurrent assigns
        # cannot both win, and a tool grant is never ambiguous.
        Index(
            "uq_assignments_live_task",
            "task_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
        Index(
            "uq_assignments_live_session",
            "session_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
        CheckConstraint(
            f"outcome IN {sql_in([o.value for o in AssignmentOutcome])}", name="outcome"
        ),
    )


class TaskStart(Base):
    """A session Beacon started on a machine for one queued task.

    Beacon chose the session's id (``start_session``'s ``session_id``), so
    the session's first event names it: that event leases the task to the
    session (``linked_at``) and carries the brief on its answer. Until then
    the start is open; it fails (``failed_at``, ``outcome`` says why) when
    the agent refuses, the session never reports, or the task is taken.
    """

    __tablename__ = "task_starts"

    start_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(Text, ForeignKey("tasks.task_id", ondelete="CASCADE"))
    action_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_actions.action_id", ondelete="CASCADE")
    )
    # No foreign key: the session row exists only once its first event is in.
    session_id: Mapped[str] = mapped_column(Text)
    machine: Mapped[str] = mapped_column(Text)
    tool: Mapped[str] = mapped_column(Text)
    # The knowledge pack, built when the start was asked for (the embedder
    # is never called while an event is being ingested).
    knowledge: Mapped[str | None] = mapped_column(Text)
    # False: a dialog was open in the new terminal, so the kickoff prompt was
    # not typed; None: no answer from the agent yet, or no prompt involved.
    prompt_sent: Mapped[bool | None] = mapped_column(Boolean)
    created_by_kind: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    linked_at: Mapped[datetime | None] = mapped_column(Timestamp)
    failed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    outcome: Mapped[str | None] = mapped_column(Text)
    # Beacon's own sentence for a failure (never the agent's text).
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # One open start per task: two clicks cannot start two sessions.
        Index(
            "uq_task_starts_open",
            "task_id",
            unique=True,
            postgresql_where=text("linked_at IS NULL AND failed_at IS NULL"),
        ),
        # Every ingested event looks its session up here.
        Index("uq_task_starts_session_id", "session_id", unique=True),
        Index("ix_task_starts_action_id", "action_id"),
        CheckConstraint("tool IN ('claude', 'omp')", name="tool"),
        CheckConstraint(
            f"outcome IS NULL OR outcome IN {sql_in([o.value for o in TaskStartOutcome])}",
            name="outcome",
        ),
        CheckConstraint(f"created_by_kind IN {ACTOR_KINDS_SQL}", name="created_by_kind"),
    )


class Directive(Base):
    """The outbox: one message for one session, delivered at most once, on
    the response to one of its hooks."""

    __tablename__ = "directives"

    directive_id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sessions.session_id", ondelete="CASCADE")
    )
    task_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("tasks.task_id", ondelete="CASCADE")
    )
    assignment_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("assignments.assignment_id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(Text)
    # Rebuilt by the kind's validator: only the fields the kind defines.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    created_by_kind: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    delivered_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Unique: one event carries at most one directive, and a retried event
    # finds the directive it already carried.
    delivered_event_id: Mapped[str | None] = mapped_column(Text, unique=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        # Keeps the lookup on every carrying hook cheap: only pending rows.
        Index(
            "ix_directives_pending",
            "session_id",
            "created_at",
            postgresql_where=text("delivered_at IS NULL AND cancelled_at IS NULL"),
        ),
        Index("ix_directives_task_id", "task_id"),
        # A session's replies, newest first (the panel's list of them).
        Index("ix_directives_session_id_created_at", "session_id", "created_at"),
        CheckConstraint(f"kind IN {sql_in([k.value for k in DirectiveKind])}", name="kind"),
        CheckConstraint(f"created_by_kind IN {ACTOR_KINDS_SQL}", name="created_by_kind"),
    )


class ToolGrant(Base):
    """Permission for a session to skip the prompt for one named tool, for
    a short time, while it holds one particular assignment. Allow-only."""

    __tablename__ = "tool_grants"

    grant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    assignment_id: Mapped[str] = mapped_column(
        Text, ForeignKey("assignments.assignment_id", ondelete="CASCADE")
    )
    tool: Mapped[str] = mapped_column(Text)
    granted_at: Mapped[datetime] = mapped_column(Timestamp)
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    granted_by_kind: Mapped[str] = mapped_column(Text)
    granted_by_id: Mapped[str] = mapped_column(Text)
    revoked_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Why it exists: created with the assignment, or by answer_permission.
    reason: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        Index(
            "ix_tool_grants_live",
            "assignment_id",
            "tool",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        CheckConstraint("reason IN ('assignment', 'answer_permission')", name="reason"),
        CheckConstraint("expires_at > granted_at", name="expires_after_granted"),
        CheckConstraint(f"granted_by_kind IN {ACTOR_KINDS_SQL}", name="granted_by_kind"),
    )


class ExecutionSpec(Base):
    """One generation of a task's execution spec (docs/specs.md): a model's
    plan written before a session takes the task. A task keeps its earlier
    generations; ``is_current`` marks the one the board shows.

    A row without a task is a draft, generated in the New task dialog before
    the task exists; creating the task attaches it (or the cleanup job
    deletes it after a week)."""

    __tablename__ = "task_specs"

    spec_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("tasks.task_id", ondelete="CASCADE")
    )
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    # A flag rather than tasks.spec_id: a column on tasks pointing back here
    # would make the two tables reference each other.
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(Text)
    # The model that writes (or wrote) it.
    model: Mapped[str] = mapped_column(Text)
    # SHA-256 of the title, brief and acceptance the generation read
    # (specs/content.py inputs_sha): a task edited since has a stale spec.
    inputs_sha: Mapped[str] = mapped_column(Text)
    complexity: Mapped[str | None] = mapped_column(Text)
    complexity_reason: Mapped[str | None] = mapped_column(Text)
    # Derived from complexity, never chosen: S fast, M standard, L/XL strong.
    model_tier: Mapped[str | None] = mapped_column(Text)
    # Lists of strings (capped in specs/content.py). Model output over
    # agent-written data: the panel shows them as text, never as links.
    approach: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    tests: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    risks: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    open_questions: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # [{kind, ref, title}]: what the generation read (specs/content.py Source).
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When it was generated (or failed).
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    created_by_kind: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[str] = mapped_column(Text)
    # The owner's last edit of the content.
    edited_at: Mapped[datetime | None] = mapped_column(Timestamp)
    edited_by_id: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # One current spec per task, and at most one generation of it open:
        # the database holds the line even if two requests race.
        Index(
            "uq_task_specs_current",
            "task_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "uq_task_specs_open",
            "task_id",
            unique=True,
            # nosemgrep: avoid-sqlalchemy-text -- fixed SQL, values bound
            postgresql_where=text(f"task_id IS NOT NULL AND status IN {sql_in(OPEN_STATUSES)}"),
        ),
        # A task's generations, newest last (the detail page, the board's marks).
        Index("ix_task_specs_task_created", "task_id", "created_at"),
        # The cleanup job's scan: drafts nobody attached.
        Index(
            "ix_task_specs_drafts",
            "created_at",
            postgresql_where=text("task_id IS NULL"),
        ),
        CheckConstraint(f"status IN {sql_in([s.value for s in SpecStatus])}", name="status"),
        CheckConstraint(
            f"complexity IS NULL OR complexity IN {sql_in(COMPLEXITIES)}", name="complexity"
        ),
        CheckConstraint(
            f"model_tier IS NULL OR model_tier IN {sql_in(MODEL_TIERS)}", name="model_tier"
        ),
        CheckConstraint(
            "NOT is_current OR (task_id IS NOT NULL AND status = 'done')",
            name="current_is_a_done_task_spec",
        ),
        CheckConstraint(f"created_by_kind IN {ACTOR_KINDS_SQL}", name="created_by_kind"),
    )
