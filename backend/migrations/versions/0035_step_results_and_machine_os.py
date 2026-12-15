"""Step results on events, and the OS a machine runs.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-15

``events.result`` is one line of what a tool returned ("12 passed in 1.84s"), sent by reporters
whose machine opted in with ``BEACON_TOOL_RESULTS=1``. ``machines.os`` and ``machines.arch`` are
what the reporter says the machine runs ("macOS 15.1", "arm64"), sent at enrollment and with each
SessionStart. All three are nullable: older events and machines have none. The downgrade drops the
three columns and the values in them, which only this revision's code ever wrote.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("result", sa.Text(), nullable=True))
    op.add_column("machines", sa.Column("os", sa.Text(), nullable=True))
    op.add_column("machines", sa.Column("arch", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("machines", "arch")
    op.drop_column("machines", "os")
    op.drop_column("events", "result")
