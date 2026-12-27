"""Two ledger visibilities: ``shared`` and ``private``; no more audiences.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-15

The lan / cloud split goes (decision D6). Every non-human reader (sessions,
MCP, the hook digest, the chat and its embedder, checkpoints, the KB export)
reads ``shared`` entries only; ``private`` ones are for the panel alone.

Upgrade:

* ``lan-only`` entries become ``shared``: every agent can read them from now
  on. The migration logs how many rows it rewrote. The entry tables are
  append-only (a trigger refuses every UPDATE), so the trigger is dropped
  around the UPDATE and put back, as in 0012 / 0015.
* the visibility CHECK of ``ledger`` and ``ephemeral`` allows the two values;
* ``machines.audience`` and ``enrollments.audience`` (0013) are dropped;
* embedded ``private`` ledger chunks are deleted (nothing may read them any
  more) and the ``ledger_entry`` embed cursor is reset, so the former
  ``lan-only`` entries are scanned and embedded (the content hash makes a
  second visit of an embedded entry a no-op).

The downgrade is lossy: it restores the old CHECKs without rewriting a row
(which ``shared`` rows were ``lan-only`` is not recorded, and every reader
could read them anyway, so nothing new is exposed), brings the audience
columns back as ``cloud`` for every machine and invitation (the narrow
audience, as 0013 did) and does not restore purged embeddings (derived data).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The logger alembic prints "Running upgrade ..." with, so the count shows
# up next to it.
log = logging.getLogger("alembic.runtime.migration")

# Spelled out, not imported: a migration is a snapshot of the schema on the
# day it was written.
OLD_VISIBILITIES = ("shared", "lan-only", "private")
NEW_VISIBILITIES = ("shared", "private")
ENTRY_TABLES = ("ledger", "ephemeral")
AUDIENCES = ("cloud", "lan")
AUDIENCE_TABLES = ("machines", "enrollments")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(repr(v) for v in values) + ")"


def _set_visibilities(values: Sequence[str]) -> None:
    for table in ENTRY_TABLES:
        # On a partitioned table the constraint is inherited by every partition.
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_visibility")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_visibility "
            f"CHECK ({_in('visibility', values)})"
        )


def _lan_only_to_shared(table: str) -> None:
    update = f"UPDATE {table} SET visibility = 'shared' WHERE visibility = 'lan-only'"
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
    op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    if op.get_context().as_sql:
        # `alembic upgrade --sql` writes a script and reads nothing back.
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
        op.execute(update)
    else:
        # nosemgrep: avoid-sqlalchemy-text -- constants, no input
        rewritten = op.get_bind().execute(sa.text(update)).rowcount
        log.warning(
            "%d lan-only entries in %s are now shared: every agent can read them", rewritten, table
        )
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
    op.execute(
        f"""
        CREATE TRIGGER {table}_append_only
        BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION ledger_append_only()
        """
    )


def upgrade() -> None:
    # Rows first: the tighter CHECK would refuse the table otherwise.
    for table in ENTRY_TABLES:
        _lan_only_to_shared(table)
    _set_visibilities(NEW_VISIBILITIES)

    op.execute("UPDATE embeddings SET visibility = 'shared' WHERE visibility = 'lan-only'")
    op.execute(
        "DELETE FROM embeddings WHERE source_kind = 'ledger_entry' AND visibility = 'private'"
    )
    op.execute("DELETE FROM embed_cursors WHERE source_kind = 'ledger_entry'")

    for table in AUDIENCE_TABLES:
        op.drop_constraint(op.f(f"ck_{table}_audience"), table, type_="check")
        op.drop_column(table, "audience")


def downgrade() -> None:
    for table in AUDIENCE_TABLES:
        op.add_column(
            table, sa.Column("audience", sa.Text(), nullable=False, server_default="cloud")
        )
        op.create_check_constraint(op.f(f"ck_{table}_audience"), table, _in("audience", AUDIENCES))
    _set_visibilities(OLD_VISIBILITIES)
