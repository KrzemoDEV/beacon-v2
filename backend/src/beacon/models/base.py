"""What every table module shares: the timestamp type, the stored enums, the
actor vocabulary and the helper that writes a CHECK's list of words."""

from collections.abc import Sequence
from typing import Literal, get_args

from sqlalchemy import DateTime, Enum

from beacon.domain.status import SessionStatus
from beacon.domain.tasks import TaskStatus

# Stored as short text ("idle", "working", ...) with a CHECK constraint, not
# as a native Postgres ENUM type: adding a value to a native enum needs
# special migration handling, a CHECK constraint is just replaced.
# values_callable stores the values ("idle"), not the member names ("IDLE").
session_status = Enum(
    SessionStatus,
    name="session_status",
    native_enum=False,
    create_constraint=True,
    length=16,
    values_callable=lambda enum: [member.value for member in enum],
)

task_status = Enum(
    TaskStatus,
    name="task_status",
    native_enum=False,
    create_constraint=True,
    length=16,
    values_callable=lambda enum: [member.value for member in enum],
)

# timezone=True maps to Postgres `timestamptz`. Every timestamp Beacon stores
# is timezone-aware; naive datetimes are a classic source of off-by-an-hour bugs.
Timestamp = DateTime(timezone=True)


def sql_in(values: Sequence[str]) -> str:
    """``('a', 'b')``: a list of fixed words for an ``IN`` in a CHECK."""
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


# Who an audited write was made by (PLAN-004 §2.3; ``auth/principals.py``)
# and how it ended. The CHECK constraints are built from these lists and the
# audit API validates its filters against them, so a new kind is added here
# (plus a migration for the constraints), nowhere else. ``kb`` is the KB link
# (the writer and the poller), kept apart from ``orchestrator`` (the chat).
ActorKind = Literal[
    "human", "machine", "session", "orchestrator", "kb", "policy", "agent_conn", "system"
]
# refused: the KB link declined a write (a conflict or a secret).
AuditOutcome = Literal["ok", "denied", "error", "refused"]
# get_args() turns a Literal into the tuple of its values.
ACTOR_KINDS: tuple[ActorKind, ...] = get_args(ActorKind)
AUDIT_OUTCOMES: tuple[AuditOutcome, ...] = get_args(AuditOutcome)

# The same list as the audit table's CHECK, for every table that records an actor.
ACTOR_KINDS_SQL = sql_in(ACTOR_KINDS)

# The longest ``audit.detail`` (``audit.detail()`` builds it, one line).
AUDIT_DETAIL_MAX = 200
