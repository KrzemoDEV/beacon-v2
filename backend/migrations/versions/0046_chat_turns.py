"""Chat turns the worker owns, and the events they report.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-22

A turn used to live only in the app process and in one HTTP response, so it
ended with the browser tab. ``chat_turns`` is the queue the worker takes turns
from (at most one queued and one running per conversation, by partial unique
indexes); ``chat_turn_events`` is what a turn reported, numbered per turn, so a
viewer can attach late or again without a gap or a duplicate.

The downgrade drops both tables. The conversations' messages, the lasting
record of every turn, are not touched.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
STATUSES = ("queued", "running", "done", "error", "interrupted", "cancelled")
KINDS = ("status", "delta", "tool_call", "tool_result", "proposal", "done", "error")


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "chat_turns",
        sa.Column("turn_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("start_seq", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("started_at", _ts(), nullable=True),
        sa.Column("finished_at", _ts(), nullable=True),
        sa.Column("lease_until", _ts(), nullable=True),
        sa.Column("cancel_requested_at", _ts(), nullable=True),
        sa.PrimaryKeyConstraint("turn_id", name=op.f("pk_chat_turns")),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.conversation_id"],
            name=op.f("fk_chat_turns_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_chat_turns_status")),
    )
    op.create_index("ix_chat_turns_conversation", "chat_turns", ["conversation_id", "created_at"])
    for status in ("queued", "running"):
        op.create_index(
            f"uq_chat_turns_{status}",
            "chat_turns",
            ["conversation_id"],
            unique=True,
            # nosemgrep: avoid-sqlalchemy-text -- constants, no input
            postgresql_where=sa.text(f"status = '{status}'"),
        )
    op.create_table(
        "chat_turn_events",
        sa.Column("turn_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("turn_id", "seq", name=op.f("pk_chat_turn_events")),
        sa.ForeignKeyConstraint(
            ["turn_id"],
            ["chat_turns.turn_id"],
            name=op.f("fk_chat_turn_events_turn_id_chat_turns"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_chat_turn_events_kind")),
    )


def downgrade() -> None:
    op.drop_table("chat_turn_events")
    op.drop_table("chat_turns")
