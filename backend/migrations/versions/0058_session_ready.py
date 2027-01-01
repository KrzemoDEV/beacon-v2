"""The ``ready`` session status: the turn is over, the session waits for you

Revision ID: 0058
Revises: 0057
Create Date: 2027-01-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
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
    op.add_column("sessions", sa.Column("continued_at", sa.DateTime(timezone=True)))
    op.add_column(
        "sessions",
        sa.Column("turn_failed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("sessions", sa.Column("news_at", sa.DateTime(timezone=True)))
    # Until now an acknowledgement was compared with the last event, whatever it said.
    op.execute("UPDATE sessions SET news_at = last_event_received_at")
    op.alter_column("sessions", "news_at", nullable=False)
    # Sessions whose newest event ended a turn become ready. They count as seen, so the upgrade
    # does not raise an alert for every session left open. Stored events keep their status.
    # Claude Code's "waiting for your input" reminder outside a turn had made the session
    # waiting and replaced its message: it is skipped, and what it replaced comes back. (After a
    # failed tool call the turn goes on, so a Notification there is a real wait and stays.)
    # Events are ordered as ingest applied them: by their own time, clamped to five minutes past
    # receipt, then by receipt.
    op.execute(
        """
        UPDATE sessions
        SET status = answer.status, last_message = answer.message,
            turn_failed = (answer.status = 'error'),
            acked_at = CASE answer.status WHEN 'ready' THEN last_event_received_at
                ELSE acked_at END
        FROM (
            SELECT open.session_id, newest.message, CASE newest.hook_event_name
                WHEN 'Stop' THEN 'ready'
                WHEN 'StopFailure' THEN 'error'
                WHEN 'SessionEnd' THEN 'done'
                WHEN 'SessionStart' THEN 'idle'
            END AS status
            FROM sessions AS open
            CROSS JOIN LATERAL (
                SELECT hook_event_name, message FROM events
                WHERE events.session_id = open.session_id AND NOT (
                    tool = 'claude-code' AND coalesce(hook_event_name, '') = 'Notification'
                )
                ORDER BY least(event_at, received_at + interval '5 minutes') DESC,
                    received_at DESC, event_id DESC
                LIMIT 1
            ) AS newest
            WHERE (open.status IN ('idle', 'waiting') AND newest.hook_event_name = 'Stop')
                OR (open.status = 'waiting' AND newest.hook_event_name IN (
                    'StopFailure', 'SessionEnd', 'SessionStart'
                ))
                OR (open.status = 'error' AND newest.hook_event_name = 'StopFailure')
        ) AS answer
        WHERE sessions.session_id = answer.session_id
        """
    )


def downgrade() -> None:
    op.execute("UPDATE sessions SET status = 'idle' WHERE status = 'ready'")
    op.execute("UPDATE events SET status = 'idle' WHERE status = 'ready'")
    op.drop_column("sessions", "news_at")
    op.drop_column("sessions", "continued_at")
    op.drop_column("sessions", "turn_failed")
    _allow(OLD)
