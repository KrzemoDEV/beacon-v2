"""ADR drafts written by a model, reviewed by the operator (decision #47).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-22

``kb_adr_requests`` gains three states before ``pending``
(``awaiting_draft``, ``generating``, ``drafted``), ``generator`` (what
renders the page: the operator's reviewed draft or the template; existing
rows were all rendered from the template) and ``draft_id`` (the draft
published). ``kb_adr_drafts`` holds each generation: one open generation
and one current draft per request (partial unique indexes).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
OLD_STATES = ("pending", "created", "failed")
STATES = ("awaiting_draft", "generating", "drafted", "pending", "created", "failed")
GENERATORS = ("model", "template")
DRAFT_STATUSES = ("generating", "done", "failed")


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_kb_adr_requests_state"), "kb_adr_requests", type_="check")
    op.create_check_constraint(
        op.f("ck_kb_adr_requests_state"), "kb_adr_requests", _in("state", STATES)
    )
    op.add_column("kb_adr_requests", sa.Column("draft_id", sa.BigInteger(), nullable=True))
    op.add_column("kb_adr_requests", sa.Column("generator", sa.Text(), nullable=True))
    op.execute("UPDATE kb_adr_requests SET generator = 'template'")
    op.create_check_constraint(
        op.f("ck_kb_adr_requests_generator"), "kb_adr_requests", _in("generator", GENERATORS)
    )
    op.create_table(
        "kb_adr_drafts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey(
                "kb_adr_requests.id",
                ondelete="CASCADE",
                name="fk_kb_adr_drafts_request_id_kb_adr_requests",
            ),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=True),
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "sources", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("head_sha", sa.Text(), nullable=True),
        sa.Column("task_id", sa.Text(), nullable=True),
        sa.Column("repo", sa.Text(), nullable=True),
        sa.Column("pull_number", sa.Integer(), nullable=True),
        sa.Column("pull_hint", sa.Integer(), nullable=True),
        sa.Column("compare_hint", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("started_at", _ts(), nullable=True),
        sa.Column("finished_at", _ts(), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_adr_drafts")),
        sa.CheckConstraint(_in("status", DRAFT_STATUSES), name=op.f("ck_kb_adr_drafts_status")),
    )
    op.create_index("ix_kb_adr_drafts_request", "kb_adr_drafts", ["request_id"])
    op.create_index(
        "uq_kb_adr_drafts_generating",
        "kb_adr_drafts",
        ["request_id"],
        unique=True,
        postgresql_where=sa.text("status = 'generating'"),
    )
    op.create_index(
        "uq_kb_adr_drafts_current",
        "kb_adr_drafts",
        ["request_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )


def downgrade() -> None:
    op.drop_table("kb_adr_drafts")
    # Requests still waiting for a draft have no job: fail them, so the
    # panel's Retry creates the page from the template.
    op.execute(
        "UPDATE kb_adr_requests SET state = 'failed', done_at = now(), "
        "error = 'ADR draft support was removed; retry to create the page from the template' "
        "WHERE state IN ('awaiting_draft', 'generating', 'drafted')"
    )
    op.drop_constraint(op.f("ck_kb_adr_requests_generator"), "kb_adr_requests", type_="check")
    op.drop_column("kb_adr_requests", "generator")
    op.drop_column("kb_adr_requests", "draft_id")
    op.drop_constraint(op.f("ck_kb_adr_requests_state"), "kb_adr_requests", type_="check")
    op.create_check_constraint(
        op.f("ck_kb_adr_requests_state"), "kb_adr_requests", _in("state", OLD_STATES)
    )
