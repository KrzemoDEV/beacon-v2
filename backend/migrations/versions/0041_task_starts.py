"""Task starts: a session started on a machine for one task.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-20

The Assign dialog can start a new session for a queued task. Beacon picks
the new session's id and sends it with ``start_session``; this row remembers
which task that session is for, until the session's first event arrives and
the task is leased to it (``linked_at``), or the start fails
(``failed_at``, with the reason in ``outcome``).

No foreign key to ``sessions``: the session row only exists once its first
event is in. One partial unique index allows one open start per task.

The downgrade drops the table, and with it the record of every start: data
this migration's feature created, nothing older.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
ACTOR_KINDS = ("human", "machine", "session", "orchestrator", "policy", "agent_conn", "system")
TOOLS = ("claude", "omp")
OUTCOMES = ("linked", "start_failed", "no_session", "task_taken")


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "task_starts",
        sa.Column("start_id", sa.Text(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Text(),
            sa.ForeignKey("tasks.task_id", ondelete="CASCADE", name="fk_task_starts_task_id_tasks"),
            nullable=False,
        ),
        sa.Column(
            "action_id",
            sa.Text(),
            sa.ForeignKey(
                "agent_actions.action_id",
                ondelete="CASCADE",
                name="fk_task_starts_action_id_agent_actions",
            ),
            nullable=False,
        ),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("machine", sa.Text(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("knowledge", sa.Text(), nullable=True),
        sa.Column("prompt_sent", sa.Boolean(), nullable=True),
        sa.Column("created_by_kind", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Text(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("linked_at", _ts(), nullable=True),
        sa.Column("failed_at", _ts(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(_in("tool", TOOLS), name=op.f("ck_task_starts_tool")),
        sa.CheckConstraint(
            "outcome IS NULL OR " + _in("outcome", OUTCOMES), name=op.f("ck_task_starts_outcome")
        ),
        sa.CheckConstraint(
            _in("created_by_kind", ACTOR_KINDS), name=op.f("ck_task_starts_created_by_kind")
        ),
    )
    op.create_index(
        "uq_task_starts_open",
        "task_starts",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("linked_at IS NULL AND failed_at IS NULL"),
    )
    op.create_index("uq_task_starts_session_id", "task_starts", ["session_id"], unique=True)
    op.create_index("ix_task_starts_action_id", "task_starts", ["action_id"])


def downgrade() -> None:
    # Dropping the table drops its indexes and constraints with it.
    op.drop_table("task_starts")
