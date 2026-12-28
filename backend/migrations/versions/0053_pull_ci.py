"""The CI state of a pull request's head commit

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-28

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pull_requests", sa.Column("ci", postgresql.JSONB(), nullable=True))
    op.add_column(
        "pull_requests", sa.Column("ci_checked_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("pull_requests", "ci_checked_at")
    op.drop_column("pull_requests", "ci")
