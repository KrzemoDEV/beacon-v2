"""Details of Beacon's KB pages, and the ADR a new ADR supersedes.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-15

``kb_writes`` gains:

* ``conflict_reason`` (``edited`` / ``deleted``, NULL when not in conflict),
  which was only text in ``last_error`` so far. Rows in conflict get it from
  that text: ``deleted outside Beacon`` is ``deleted``, every other conflict
  (an edit, a page in the way, a read-back mismatch) is ``edited``;
* ``state_changed_at``, when ``state`` last changed. A row in conflict gets
  its ``conflict_at``; for the others the time is not recorded anywhere
  (a detach was only audited), so they stay NULL until their next change;
* ``private_left_out``, how many ``private`` ledger entries the last render
  left out (0 until the next writer cycle counts them).

``kb_adr_requests`` gains ``supersedes_entry_id``, the accepted entry a new
acceptance replaced, and ``supersedes_ref``, that entry's ADR page as the new
page names it (looked up when the page is created); NULL for every existing
request.

The downgrade drops the five columns; nothing else depends on them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("kb_writes", sa.Column("conflict_reason", sa.Text(), nullable=True))
    op.add_column(
        "kb_writes", sa.Column("state_changed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "kb_writes",
        sa.Column("private_left_out", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.execute(
        "UPDATE kb_writes SET "
        "conflict_reason = CASE WHEN last_error = 'deleted outside Beacon' "
        "THEN 'deleted' ELSE 'edited' END, "
        "state_changed_at = conflict_at "
        "WHERE state = 'conflict'"
    )
    op.create_check_constraint(
        op.f("ck_kb_writes_conflict_reason"),
        "kb_writes",
        "conflict_reason IN ('edited', 'deleted')",
    )
    op.add_column("kb_adr_requests", sa.Column("supersedes_entry_id", sa.Text(), nullable=True))
    op.add_column("kb_adr_requests", sa.Column("supersedes_ref", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("kb_adr_requests", "supersedes_ref")
    op.drop_column("kb_adr_requests", "supersedes_entry_id")
    op.drop_constraint(op.f("ck_kb_writes_conflict_reason"), "kb_writes", type_="check")
    op.drop_column("kb_writes", "private_left_out")
    op.drop_column("kb_writes", "state_changed_at")
    op.drop_column("kb_writes", "conflict_reason")
