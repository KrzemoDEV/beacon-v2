"""A task waits for several tasks; a filed task remembers where it came from

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-29

``task_dependencies`` replaces the column ``tasks.depends_on``, which could
name only one task; every stored dependency moves over.
``tasks.origin_task_id`` is the task a session held when it filed this one
(MCP ``task_create``). Tasks filed before this migration keep NULL: until now
the origin was only a sentence in the brief.

The column goes in the same release as the code that read it, like the
audience columns in 0028: the app container migrates before it serves, and a
worker of the old version fails its lease queries until it is restarted.

The downgrade is lossy: one column holds one task, so of several dependencies
the oldest task is kept, and origins are dropped.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "task_dependencies",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("depends_on", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("task_id", "depends_on", name="pk_task_dependencies"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.task_id"],
            ondelete="CASCADE",
            name="fk_task_dependencies_task_id_tasks",
        ),
        sa.ForeignKeyConstraint(
            ["depends_on"],
            ["tasks.task_id"],
            ondelete="RESTRICT",
            name="fk_task_dependencies_depends_on_tasks",
        ),
        sa.CheckConstraint(
            "task_id <> depends_on", name=op.f("ck_task_dependencies_not_on_itself")
        ),
    )
    op.create_index("ix_task_dependencies_depends_on", "task_dependencies", ["depends_on"])
    op.execute(
        "INSERT INTO task_dependencies (task_id, depends_on) "
        "SELECT task_id, depends_on FROM tasks "
        "WHERE depends_on IS NOT NULL AND depends_on <> task_id"
    )
    op.drop_column("tasks", "depends_on")

    op.add_column("tasks", sa.Column("origin_task_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_tasks_origin_task_id_tasks",
        "tasks",
        "tasks",
        ["origin_task_id"],
        ["task_id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_tasks_origin_task_id", "tasks", ["origin_task_id"])


def downgrade() -> None:
    op.drop_index("ix_tasks_origin_task_id", table_name="tasks")
    op.drop_constraint("fk_tasks_origin_task_id_tasks", "tasks", type_="foreignkey")
    op.drop_column("tasks", "origin_task_id")

    op.add_column("tasks", sa.Column("depends_on", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_tasks_depends_on_tasks",
        "tasks",
        "tasks",
        ["depends_on"],
        ["task_id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "UPDATE tasks SET depends_on = ("
        "SELECT d.depends_on FROM task_dependencies d JOIN tasks p ON p.task_id = d.depends_on "
        "WHERE d.task_id = tasks.task_id ORDER BY p.created_at, p.task_id LIMIT 1)"
    )
    op.drop_index("ix_task_dependencies_depends_on", table_name="task_dependencies")
    op.drop_table("task_dependencies")
