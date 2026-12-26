"""The machine agent's closed vocabulary (PLAN-009, ADR-035): the six
action kinds, the states an action goes through, the platforms.

Here rather than in ``beacon/agents`` because the models build their CHECK
constraints from these names, and the models must not import the gateway.
The agent has its own copy in ``agent/src/beacon_agent/protocol.py``; the
shared fixtures in ``agent/protocol/examples`` keep the two in step.
"""

from enum import StrEnum


class AgentActionKind(StrEnum):
    LIST_SESSIONS = "list_sessions"
    START_SESSION = "start_session"
    SEND_INPUT = "send_input"
    STOP_SESSION = "stop_session"
    # A session a human started (Beacon only stops its own with stop_session):
    # by its tmux pane or its process id, under the agent's own guards.
    KILL_SESSION = "kill_session"
    # A code review of a pull request's snapshot, by OMP on the machine.
    REVIEW_PULL = "review_pull"


class AgentActionState(StrEnum):
    QUEUED = "queued"  # stored; not on the wire yet
    SENT = "sent"  # written to the machine's socket
    ACCEPTED = "accepted"  # the agent acked it and is executing
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # the agent ran it (or refused it) and said why
    EXPIRED = "expired"  # past expires_at before a result came
    REJECTED = "rejected"  # the agent's ack said no


# The states nothing changes after.
TERMINAL_STATES = frozenset(
    {
        AgentActionState.SUCCEEDED,
        AgentActionState.FAILED,
        AgentActionState.EXPIRED,
        AgentActionState.REJECTED,
    }
)
# The states a reconnecting agent is sent again (unless expired).
OPEN_STATES = frozenset({AgentActionState.QUEUED, AgentActionState.SENT, AgentActionState.ACCEPTED})

PLATFORMS = ("darwin", "linux", "win32")

# The error codes an agent may report (closed, like the kinds).
ERROR_CODES = frozenset(
    {
        "unsupported",
        "invalid_params",
        "not_found",
        "not_managed",
        "not_allowed",
        "busy",
        "cwd_not_allowed",
        "limit_reached",
        "expired",
        "claude_missing",
        "omp_missing",
        "tmux_missing",
        "spawn_failed",
        "internal",
    }
)
