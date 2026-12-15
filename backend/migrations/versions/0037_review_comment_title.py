"""A review comment the model drafts gets a short title.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-15

The review page lists the model's findings by a one-line name. Until now the
panel cut the first sentence of the comment's body for it, which is often a
whole line of prose. The review model now writes a short ``title`` per
finding (``review_model/review.py``); it is stored next to the body.

``review_comments.title`` is NULL for the operator's own drafts and for every
comment drafted before this revision: the panel falls back to the first
sentence of the body for those. The CHECK mirrors the schema's bound
(``domain.reviews.MAX_FINDING_TITLE``), so a row written around the code is
held to it too. Adding a nullable column rewrites no rows.

The downgrade drops the column with the titles in it, which only this
revision's code wrote.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_TITLE = 80


def upgrade() -> None:
    op.add_column("review_comments", sa.Column("title", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_review_comments_title_length"),
        "review_comments",
        f"title IS NULL OR char_length(title) BETWEEN 1 AND {MAX_TITLE}",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_review_comments_title_length"), "review_comments", type_="check")
    op.drop_column("review_comments", "title")
