"""When a machine's not-yet-allowed agent last tried to connect.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-28

The gateway refuses such an agent before the upgrade, so without this the panel
cannot tell "no agent installed" from "an agent is waiting to be allowed".
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("machines", sa.Column("agent_refused_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("machines", "agent_refused_at")
