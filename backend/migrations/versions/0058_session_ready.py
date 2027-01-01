"""The ``ready`` session status: the turn is over, the session waits for you

Revision ID: 0058
Revises: 0057
Create Date: 2027-01-01

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = ("idle", "working", "waiting", "error", "done")
NEW = ("idle", "working", "ready", "waiting", "error", "done")
TABLES = ("sessions", "events")


def _allow(statuses: tuple[str, ...]) -> None:
    words = ", ".join(f"'{status}'" for status in statuses)
    for table in TABLES:
        name = op.f(f"ck_{table}_session_status")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"status IN ({words})")


def upgrade() -> None:
    _allow(NEW)
    # Sessions whose newest event ended a turn. They count as seen, so the upgrade does not
    # raise an alert for every session left open. Stored events keep the status they came with.
    op.execute(
        """
        UPDATE sessions SET status = 'ready', acked_at = last_event_received_at
        WHERE status = 'idle' AND (
            SELECT hook_event_name FROM events
            WHERE events.session_id = sessions.session_id
            ORDER BY received_at DESC, event_id DESC LIMIT 1
        ) = 'Stop'
        """
    )


def downgrade() -> None:
    op.execute("UPDATE sessions SET status = 'idle' WHERE status = 'ready'")
    op.execute("UPDATE events SET status = 'idle' WHERE status = 'ready'")
    _allow(OLD)
