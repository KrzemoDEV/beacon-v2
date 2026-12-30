"""A credential of its own for each machine's agent.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-29

The agent logged in with the reporter's machine token, so neither could be
revoked alone. NULL means none was issued: agents that ran on the reporter's
token are refused until the operator issues one (docs/agent.md). The downgrade
drops the issued credentials.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNIQUE = "uq_machines_agent_token_hash"


def upgrade() -> None:
    op.add_column("machines", sa.Column("agent_token_hash", sa.Text()))
    op.add_column("machines", sa.Column("agent_token_issued_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint(UNIQUE, "machines", ["agent_token_hash"])


def downgrade() -> None:
    op.drop_constraint(UNIQUE, "machines", type_="unique")
    op.drop_column("machines", "agent_token_issued_at")
    op.drop_column("machines", "agent_token_hash")
