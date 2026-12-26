"""The agent action kind ``review_pull``.

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-26

A code review of a pull request's snapshot, run by OMP on a machine: the
``agent_actions.kind`` CHECK is widened. The downgrade deletes those actions
(the narrowed CHECK would refuse them).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("list_sessions", "start_session", "send_input", "stop_session", "kill_session")
NEW_KINDS = (*OLD_KINDS, "review_pull")


def _set_kinds(kinds: Sequence[str]) -> None:
    name = op.f("ck_agent_actions_kind")
    op.drop_constraint(name, "agent_actions", type_="check")
    values = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint(name, "agent_actions", f"kind IN ({values})")


def upgrade() -> None:
    _set_kinds(NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM agent_actions WHERE kind = 'review_pull'")
    _set_kinds(OLD_KINDS)
