"""A session's tool call in flight.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-20

``sessions.tool_call_since``: when the newest event was a ``PreToolUse``;
NULL once any other event follows. A session running one long tool call sends
nothing until it ends, so the lease sweep and the ``stale`` flag use this to
keep it live up to ``domain.status.TOOL_CALL_MAX``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sessions", sa.Column("tool_call_since", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("sessions", "tool_call_since")
