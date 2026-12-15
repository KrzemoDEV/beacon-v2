"""The review model's verdict and the step plan of a review run.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-15

``review_runs.verdict``: whether the model would merge the pull request
(``merge``, ``changes`` or ``unclear``), written by the run's last step. It
is NULL for a run that is open or failed, for one where the model was not
called, and for every run that finished before this migration.

``review_runs.plan``: JSONB ``{"planned": [paths], "skipped": [{"path",
"reason"}]}``, written once by the run's first step: the files the steps will
read, in order, and the files the model will not read, with the reason.
NULL until the first step, and for runs from before this migration.

Upgrade: both columns are added nullable, so no row changes.

Downgrade: the CHECK and both columns are dropped, and the values with them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
VERDICTS = ("merge", "changes", "unclear")


def upgrade() -> None:
    op.add_column("review_runs", sa.Column("verdict", sa.Text(), nullable=True))
    op.add_column("review_runs", sa.Column("plan", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        op.f("ck_review_runs_verdict"),
        "review_runs",
        "verdict IS NULL OR verdict IN (" + ", ".join(repr(v) for v in VERDICTS) + ")",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_review_runs_verdict"), "review_runs", type_="check")
    op.drop_column("review_runs", "plan")
    op.drop_column("review_runs", "verdict")
