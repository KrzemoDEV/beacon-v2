"""The KB link gets its own actor kind, and audit rows a readable detail.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-15

* Actor kind ``kb``: the KB writer and the KB poller (``kb-writer``,
  ``kb-poller``) acted as ``orchestrator``, the chat's kind, so the panel
  counted the KB link as "AI". Every CHECK built from the actor vocabulary
  (``models.ACTOR_KINDS``) is widened to take ``kb``.
* Existing rows are relabelled so the panel's counts stay truthful. Only two
  places hold rows of the KB link: ``audit`` (``actor_id`` ``kb-writer`` or
  ``kb-poller``) and the ledger (entries with ``source = 'beacon://kb'``,
  which only the poller writes). Both are append-only, so, as in ``0015``,
  their triggers are dropped around the UPDATE and put back. No other table
  with an actor kind is written by the KB link.
* ``audit.detail``: a short line in Beacon's own words (``audit.detail()``),
  at most 200 characters with no control characters. Existing rows keep NULL
  and the panel shows their digest; adding a column fires no row trigger.

The downgrade maps every ``kb`` back to ``orchestrator`` (what the code
before this revision wrote), narrows the CHECKs again and drops
``audit.detail`` with the details in it, which only this revision's code
wrote.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("human", "machine", "session", "orchestrator", "policy", "agent_conn", "system")
NEW_KINDS = ("human", "machine", "session", "orchestrator", "kb", "policy", "agent_conn", "system")

# (table, column) of every CHECK built from the actor vocabulary; the
# constraint is ck_<table>_<column>.
ACTOR_COLUMNS = (
    ("audit", "actor_kind"),
    ("tasks", "created_by_kind"),
    ("directives", "created_by_kind"),
    ("tool_grants", "granted_by_kind"),
    ("ledger", "actor_kind"),
    ("ephemeral", "actor_kind"),
    ("ledger_retracted", "by_actor_kind"),
    ("proposals", "decided_by_kind"),
    ("agent_actions", "actor_kind"),
    ("code_reviews", "actor_kind"),
    ("task_specs", "created_by_kind"),
)

KB_ACTOR_IDS = "('kb-writer', 'kb-poller')"
KB_SOURCE = "beacon://kb"
DETAIL_MAX = 200


def _in(values: Sequence[str]) -> str:
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


def _set_kinds(kinds: Sequence[str]) -> None:
    for table, column in ACTOR_COLUMNS:
        name = op.f(f"ck_{table}_{column}")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN {_in(kinds)}")


def _without_trigger(table: str, function: str, statement: str) -> None:
    """Run ``statement`` on an append-only table with its trigger lifted."""
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
    op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    op.execute(statement)
    # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
    op.execute(
        f"""
        CREATE TRIGGER {table}_append_only
        BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION {function}()
        """
    )


def upgrade() -> None:
    op.add_column("audit", sa.Column("detail", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_audit_detail"),
        "audit",
        f"detail IS NULL OR (char_length(detail) <= {DETAIL_MAX} AND detail !~ '[[:cntrl:]]')",
    )
    _set_kinds(NEW_KINDS)
    _without_trigger(
        "audit",
        "audit_append_only",
        "UPDATE audit SET actor_kind = 'kb' "
        f"WHERE actor_kind = 'orchestrator' AND actor_id IN {KB_ACTOR_IDS}",
    )
    for table in ("ledger", "ephemeral"):
        _without_trigger(
            table,
            "ledger_append_only",
            f"UPDATE {table} SET actor_kind = 'kb' "
            f"WHERE actor_kind = 'orchestrator' AND source = '{KB_SOURCE}'",
        )


def downgrade() -> None:
    for table, column in ACTOR_COLUMNS:
        statement = f"UPDATE {table} SET {column} = 'orchestrator' WHERE {column} = 'kb'"
        if table == "audit":
            _without_trigger(table, "audit_append_only", statement)
        elif table in ("ledger", "ephemeral"):
            _without_trigger(table, "ledger_append_only", statement)
        else:
            # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
            op.execute(statement)
    _set_kinds(OLD_KINDS)
    op.drop_constraint(op.f("ck_audit_detail"), "audit", type_="check")
    op.drop_column("audit", "detail")
