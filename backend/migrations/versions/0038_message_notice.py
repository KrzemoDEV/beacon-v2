"""The outcome of a proposal as fields on its chat notice.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-15

When a proposal is decided or a machine's agent finishes it, Beacon writes an
``action_result`` message for the model: a "[Beacon] ..." sentence and the
outcome as JSON. The panel used to read that text to draw its notice. Text is
the wrong source for it: the model's own answers (or a session it quotes) can
say the same words. ``messages.notice`` now carries the outcome as Beacon wrote
it (``action``, ``outcome``, ``proposal_id``, ``target``, ``error_code``), and
the panel draws notices from it alone.

NULL on every other role and on notices written before this revision (the
panel shows those as a neutral line). Adding a nullable column rewrites no
rows. The downgrade drops the column: the model's text stays in ``content``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("notice", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "notice")
