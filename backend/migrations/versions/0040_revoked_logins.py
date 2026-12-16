"""Logins revoked on logout.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-16

The login cookie is signed, not stored, so deleting it in the browser was all
a logout did: a copy of the cookie kept working until it expired (30 days by
default). Logout now records the cookie's nonce here, and every request with a
login cookie checks it. A row is useless once its cookie would have expired;
logout deletes those as it goes.

The downgrade drops the table: logins revoked until then work again until they
expire, as they did before this revision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "revoked_logins",
        sa.Column("login_id", sa.Text(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("revoked_logins")
