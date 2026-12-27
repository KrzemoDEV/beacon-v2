"""Repair: ``review_runs.verdict`` and ``plan`` on databases that skipped 0030.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-16

Revision ``0030`` was first published as an empty placeholder, together with
0031 and 0032; later it was rewritten under the same id to add
``review_runs.verdict``, ``review_runs.plan`` and the CHECK on ``verdict``
(see ``0030_review_verdict_and_plan.py``). A database migrated while the
placeholder was current is stamped 0030 or later, so Alembic never runs the
rewritten file for it: it starts normally and then fails on the first model
review ("column verdict does not exist").

This revision adds what is missing and leaves what is there: both columns with
``ADD COLUMN IF NOT EXISTS`` and the CHECK only when no constraint of that name
exists. A database that did run the real 0030 is unchanged.

Downgrade: nothing. The columns and the CHECK belong to 0030, whose downgrade
drops them; this revision only makes sure they exist, so there is nothing of
its own to undo (dropping them here would also break 0030's downgrade).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written. The same values as 0030.
VERDICTS = ("merge", "changes", "unclear")
CHECK = "ck_review_runs_verdict"


def upgrade() -> None:
    op.execute("ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS verdict TEXT")
    op.execute("ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS plan JSONB")
    allowed = ", ".join(repr(v) for v in VERDICTS)
    # ADD CONSTRAINT has no IF NOT EXISTS: ask the catalog first.
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                 WHERE conname = '{CHECK}' AND conrelid = 'review_runs'::regclass
            ) THEN
                ALTER TABLE review_runs
                    ADD CONSTRAINT {CHECK} CHECK (verdict IS NULL OR verdict IN ({allowed}));
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    """Nothing to undo: see the module docstring."""
