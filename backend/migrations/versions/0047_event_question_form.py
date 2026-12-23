"""The form a session's question waits on.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-23

``events.question_form``: omp's ``ask`` form as questions and options, sent
with its Notification, so the panel can show them as controls. NULL for every
other event.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("question_form", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("events", "question_form")
