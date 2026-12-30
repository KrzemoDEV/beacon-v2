"""The default branch of a repository on GitHub

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL until the next sync reads it.
    op.add_column("github_repos", sa.Column("default_branch", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("github_repos", "default_branch")
