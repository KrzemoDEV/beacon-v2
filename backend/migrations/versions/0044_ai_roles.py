"""AI roles: which model does which job.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-21

``ai_roles``: the operator picks a model per role and may add custom roles.
One role at a time is the orchestrator (partial unique index). The built-in
roles are not seeded here: ``beacon.ai.roles.ensure_builtins`` inserts the
missing ones when the roles are listed or changed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_roles",
        sa.Column("role_id", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("builtin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("orchestrator", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("role_id", name=op.f("pk_ai_roles")),
    )
    op.create_index(
        "uq_ai_roles_orchestrator",
        "ai_roles",
        ["orchestrator"],
        unique=True,
        postgresql_where=sa.text("orchestrator"),
    )


def downgrade() -> None:
    op.drop_index("uq_ai_roles_orchestrator", table_name="ai_roles")
    op.drop_table("ai_roles")
