"""``stop_session`` joins the hard floor.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-15

Owner decision D15: the chat may never auto-run ``stop_session``, like
``start_session``, ``send_to_session`` and ``answer_permission`` (ADR-037's
hard floor).

Upgrade: a stored ``auto`` policy for ``stop_session`` becomes ``confirm``
(the migration logs how many rows it changed), then the
``ck_action_policies_hard_floor`` CHECK is rebuilt with the fourth name. The
update comes first: the tightened CHECK would refuse the old row.

The downgrade restores the three-name CHECK and does not touch a row, so a
policy changed to ``confirm`` stays ``confirm``: it fails closed (the
operator may set ``auto`` again by hand).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The logger alembic prints "Running upgrade ..." with, so the count shows
# up next to it.
log = logging.getLogger("alembic.runtime.migration")

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
OLD_FLOOR = ("answer_permission", "send_to_session", "start_session")
NEW_FLOOR = ("answer_permission", "send_to_session", "start_session", "stop_session")


def _set_floor(names: Sequence[str]) -> None:
    listed = ", ".join(repr(n) for n in names)
    op.execute("ALTER TABLE action_policies DROP CONSTRAINT ck_action_policies_hard_floor")
    op.execute(
        "ALTER TABLE action_policies ADD CONSTRAINT ck_action_policies_hard_floor "
        f"CHECK (NOT (action IN ({listed}) AND policy = 'auto'))"
    )


def upgrade() -> None:
    update = (
        "UPDATE action_policies SET policy = 'confirm', updated_at = now(), "
        "updated_by = 'migration 0033' WHERE action = 'stop_session' AND policy = 'auto'"
    )
    if op.get_context().as_sql:
        # `alembic upgrade --sql` writes a script and reads nothing back.
        op.execute(update)
    else:
        changed = op.get_bind().execute(sa.text(update)).rowcount
        log.warning("stop_session policies changed from 'auto' to 'confirm': %d", changed)
    _set_floor(NEW_FLOOR)


def downgrade() -> None:
    _set_floor(OLD_FLOOR)
