"""The proposal card and the notice: what the panel and the turn's events show.

Here, not in the API module, because the executor sends the same card on
the chat stream that the REST routes return, and writes the notices.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai import store
from beacon.domain.actions import ActionName, NoticeOutcome
from beacon.models import Proposal


class NoticeTarget(BaseModel):
    """What an action touched, by Beacon's own id."""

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
    # A stable code, when there is one: the refusal's ``ErrorCode``
    # (errors.py), the machine agent's code (agents/protocol.py), or Beacon's
    # own ``invalid_payload``, ``unexpected``, ``did_not_finish``.
    error_code: str | None


class PermissionAsk(BaseModel):
    """What the session's permission request asked for, as its hook event
    stored it: session text (redacted at ingest, like every event message)."""

    tool_name: str
    # The tool's input, as the reporter summed it up ("npm test"); None when
    # it sent the tool's name only.
    summary: str | None
    # When Beacon received the request (its own clock).
    asked_at: datetime

    @classmethod
    def from_event(cls, message: str, received_at: datetime) -> "PermissionAsk":
        # The reporter writes "Tool: input" (or the bare tool name).
        tool, sep, summary = message.partition(": ")
        return cls(tool_name=tool.strip(), summary=summary.strip() or None, asked_at=received_at)


class ProposalOut(BaseModel):
    proposal_id: str
    conversation_id: str
    message_id: str | None
    tool_call_id: str | None
    action: str
    payload: dict[str, Any]
    # The policy in force when it was made (after the floor and the
    # read-untrusted rule).
    policy: str
    status: str
    # The turn that made it had read session text: it waits for a click
    # whatever the action's policy says.
    read_untrusted: bool
    decided_by_kind: str | None
    decided_at: datetime | None
    executed_at: datetime | None
    expires_at: datetime
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    # answer_permission only: the newest permission request of the session
    # and tool the payload names, received before the proposal was made. None for
    # other actions, or when there is none (or retention removed it).
    asks_for: PermissionAsk | None

    @classmethod
    def build(cls, row: Proposal, *, asks_for: PermissionAsk | None) -> "ProposalOut":
        return cls(
            proposal_id=row.proposal_id,
            conversation_id=row.conversation_id,
            message_id=row.message_id,
            tool_call_id=row.tool_call_id,
            action=row.action,
            payload=row.payload,
            policy=row.policy,
            status=row.status,
            read_untrusted=row.read_untrusted,
            decided_by_kind=row.decided_by_kind,
            decided_at=row.decided_at,
            executed_at=row.executed_at,
            expires_at=row.expires_at,
            result=row.result,
            error=row.error,
            created_at=row.created_at,
            asks_for=asks_for,
        )


async def cards(db: AsyncSession, rows: Sequence[Proposal]) -> list[ProposalOut]:
    """The cards of ``rows``, with what each answer_permission asks for (one query)."""
    asks = await store.permission_requests(
        db, [r.proposal_id for r in rows if r.action == ActionName.ANSWER_PERMISSION.value]
    )
    return [
        ProposalOut.build(
            row,
            asks_for=(
                PermissionAsk.from_event(*asks[row.proposal_id])
                if row.proposal_id in asks
                else None
            ),
        )
        for row in rows
    ]


async def card(db: AsyncSession, row: Proposal) -> ProposalOut:
    [out] = await cards(db, [row])
    return out
