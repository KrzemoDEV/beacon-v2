"""Store the ticks of a task's acceptance criteria.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-15

A criterion is a task-list item of ``tasks.acceptance`` (``- [ ] text``,
see ``domain/criteria.py``). It has two ticks: the session's, when it reports
the work done, and the owner's, in Review. ``tasks.acceptance_checks`` holds
them as a JSONB list of ``{n, text_sha, session_at, session_id, owner_at}``.

Upgrade: the column is added ``NOT NULL DEFAULT '[]'``, so every existing
task starts with no ticks (a constant default: no table rewrite).

Downgrade: the column is dropped, and the ticks with it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column(
            "acceptance_checks",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("tasks", "acceptance_checks")
