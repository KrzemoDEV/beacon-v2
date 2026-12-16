"""The notice of an ``action_result`` message: what an approved, refused or
finished proposal did, as fields the panel draws (``messages.notice``).

Its own module, below ``store`` and ``schemas``: the store writes notices and
the schemas read them, and neither may import the other's side.
"""

from typing import Final, Literal, TypeGuard, get_args

from pydantic import BaseModel

from beacon.agents.protocol import ErrorCode as AgentErrorCode
from beacon.domain.actions import ActionName, NoticeOutcome
from beacon.errors import ErrorCode

# Beacon's own codes, for failures no service refused: a payload that no
# longer validates, a handler that broke, a run the sweep gave up on.
type ExecutorCode = Literal["invalid_payload", "unexpected", "did_not_finish"]
# Every code a notice may carry: a refusal's (errors.py), the machine
# agent's (agents/protocol.py) or the executor's own.
type NoticeCode = ErrorCode | AgentErrorCode | ExecutorCode

_AGENT_CODES: Final = frozenset(get_args(AgentErrorCode))


def is_agent_code(value: str | None) -> TypeGuard[AgentErrorCode]:
    """Whether ``value`` (an agent action's stored ``error_code``) is one of
    the agent's codes: the gateway stores only those."""
    return value in _AGENT_CODES


class NoticeTarget(BaseModel):
    """What an action touched: a task or a session by its id, a machine by
    its name."""

    kind: Literal["task", "session", "machine"]
    id: str


class ActionNotice(BaseModel):
    """An ``action_result`` message's outcome as fields (``messages.notice``).

    Built by the executor from the proposal row and what it saw happen, never
    from model output: the panel draws its notices from these fields alone,
    so a model answer in Beacon's words draws none.
    """

    action: ActionName
    outcome: NoticeOutcome
    proposal_id: str
    target: NoticeTarget | None
    # A ``NoticeCode`` when there is one. A plain string on the wire, so a
    # notice stored under an older list of codes still reads.
    error_code: str | None
