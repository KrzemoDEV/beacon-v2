"""Archived sessions, and where a session runs for the machine agent's kill.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-20

* ``sessions.archived_at`` / ``archived_by``: an archived session leaves the
  live lists and counts. Set by a human or by the session archive sweep;
  cleared by unarchive and by any new event. A partial index on
  ``last_event_received_at`` covers the live (unarchived) sessions the lists
  read.
* ``sessions.pid`` / ``tmux_target``: the agent process and the tmux pane
  the newest event reported, what ``kill_session`` aims at.
* Agent action kind ``kill_session``: the ``agent_actions.kind`` CHECK is
  widened.

The downgrade deletes the ``kill_session`` actions (the narrowed CHECK would
refuse them), narrows the CHECK and drops the columns with what they held.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("list_sessions", "start_session", "send_input", "stop_session")
NEW_KINDS = (*OLD_KINDS, "kill_session")


def _set_kinds(kinds: Sequence[str]) -> None:
    name = op.f("ck_agent_actions_kind")
    op.drop_constraint(name, "agent_actions", type_="check")
    values = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint(name, "agent_actions", f"kind IN ({values})")


def upgrade() -> None:
    op.add_column("sessions", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sessions", sa.Column("archived_by", sa.Text(), nullable=True))
    op.add_column("sessions", sa.Column("pid", sa.Integer(), nullable=True))
    op.add_column("sessions", sa.Column("tmux_target", sa.Text(), nullable=True))
    op.create_index(
        "ix_sessions_live_last_event_received_at",
        "sessions",
        ["last_event_received_at"],
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    _set_kinds(NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM agent_actions WHERE kind = 'kill_session'")
    _set_kinds(OLD_KINDS)
    op.drop_index("ix_sessions_live_last_event_received_at", table_name="sessions")
    op.drop_column("sessions", "tmux_target")
    op.drop_column("sessions", "pid")
    op.drop_column("sessions", "archived_by")
    op.drop_column("sessions", "archived_at")
