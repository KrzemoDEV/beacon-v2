"""The closed vocabulary of write actions the AI chat may propose (ADR-034),
and the policies they run under (ADR-037).

Here, apart from the payload models in ``beacon/ai/actions.py``, because the
database's CHECK constraints are built from these names too: the models
module must not import the AI package.
"""

from enum import StrEnum


class ActionName(StrEnum):
    """Every write the chat model can ask for. There is no other: no shell,
    no free-form command, behind any flag. A new action is a code change
    plus a migration (the CHECK constraint lists them)."""

    CREATE_TASK = "create_task"
    ASSIGN_TASK = "assign_task"
    ANSWER_PERMISSION = "answer_permission"
    SEND_TO_SESSION = "send_to_session"
    START_SESSION = "start_session"
    STOP_SESSION = "stop_session"
    ACK_SESSION = "ack_session"


class Policy(StrEnum):
    AUTO = "auto"  # runs as soon as it is proposed
    CONFIRM = "confirm"  # waits for Approve / Reject in the panel
    DENY = "deny"  # refused; the model is told why


# ADR-037's hard floor: the actions through which session text could steer
# machines. They can never be `auto` without a new ADR; the API, the code
# and a database CHECK each refuse it. `stop_session` joined it (owner
# decision D15): stopping a session reaches into it like starting one, and
# text a session wrote must never be able to end another session unseen.
HARD_FLOOR = frozenset(
    {
        ActionName.START_SESSION,
        ActionName.SEND_TO_SESSION,
        ActionName.ANSWER_PERMISSION,
        ActionName.STOP_SESSION,
    }
)

# A missing policy row means this (ADR-037: confirm for every action).
DEFAULT_POLICY = Policy.CONFIRM


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"  # claimed by a click (or by `auto`), executing
    REJECTED = "rejected"
    DENIED = "denied"  # by policy
    EXECUTED = "executed"
    FAILED = "failed"
    EXPIRED = "expired"


class NoticeOutcome(StrEnum):
    """How a proposal ended, as its chat notice (an ``action_result``
    message) says it."""

    EXECUTED = "executed"  # the action ran
    SENT = "sent"  # queued for the machine's agent; another notice follows
    REJECTED = "rejected"  # the operator rejected it; nothing ran
    REFUSED = "refused"  # Beacon's rules or the machine's agent refused it; nothing ran
    FAILED = "failed"  # it failed while running, or never finished
    EXPIRED = "expired"  # the machine's agent did not run it in time


MESSAGE_ROLES = ("user", "assistant", "tool", "action_result")
MESSAGE_STATES = ("complete", "interrupted", "error")
