"""The summary line of a stored tool message.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-15

A chat tool message now keeps the short server-built ``preview`` its stream
sent (``→ 4 sessions, 2 alerting``) and ``tool_ok``, whether the tool
answered, so a reloaded conversation shows the same line. Both are NULL on
other roles and on tool messages written before this revision. The downgrade
drops both columns: the full tool result stays in ``content``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("preview", sa.Text(), nullable=True))
    op.add_column("messages", sa.Column("tool_ok", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "tool_ok")
    op.drop_column("messages", "preview")
