"""Summaries of long texts.

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-31

``tldrs`` holds one summary per text (``kind`` and ``ref``), in Polish and
English. ``ref`` names a row of another table, by kind, so it is no foreign
key. The downgrade drops the summaries: each can be written again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tldrs",
        sa.Column("tldr_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("ref", sa.Text(), nullable=False),
        sa.Column("inputs_sha", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("tldr_id", name="pk_tldrs"),
        sa.UniqueConstraint("kind", "ref", name="uq_tldrs_kind_ref"),
        sa.CheckConstraint(
            "kind IN ('task', 'spec', 'review', 'ledger_entry', 'session_answer', "
            "'chat_answer', 'adr_draft')",
            name=op.f("ck_tldrs_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name=op.f("ck_tldrs_status")
        ),
    )
    op.create_index("ix_tldrs_created_at", "tldrs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_tldrs_created_at", table_name="tldrs")
    op.drop_table("tldrs")
