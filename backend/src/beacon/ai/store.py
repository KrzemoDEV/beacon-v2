"""Conversations and their messages in the database.

Every function takes the caller's session and never commits, like the
services elsewhere (the loop commits after each message, so a crash loses
at most the message being written).
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import TypedDict, Unpack

from sqlalchemy import func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai.notices import ActionNotice
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.actions import ProposalStatus
from beacon.errors import NotFound
from beacon.ids import new_id
from beacon.models import ChatMessage, Conversation, Event, Proposal
from beacon.realtime.bus import notify

DEFAULT_TITLE = "New conversation"


async def get_conversation(
    db: AsyncSession, conversation_id: str, *, for_update: bool = False
) -> Conversation:
    query = select(Conversation).where(Conversation.conversation_id == conversation_id)
    if for_update:
        query = query.with_for_update()
    found = await db.scalar(query.execution_options(populate_existing=True))
    if found is None:
        raise NotFound(f"no conversation {conversation_id!r}")
    return found


async def create_conversation(
    db: AsyncSession, title: str | None = None, model: str | None = None
) -> Conversation:
    now = utcnow()
    conversation = Conversation(
        conversation_id=new_id(),
        title=(title or "").strip() or DEFAULT_TITLE,
        model=model,
        created_at=now,
        updated_at=now,
    )
    db.add(conversation)
    await db.flush()
    await announce(db, conversation.conversation_id)
    return conversation


def model_for(conversation: Conversation, settings: Settings, default: str | None) -> str:
    """The conversation's model if it is still offered, else ``default`` (the
    orchestrator role's model, see ``beacon.ai.roles``)."""
    if conversation.model is not None and conversation.model in settings.ai_model_list:
        return conversation.model
    if default is None:
        raise ValueError("AI is not configured")
    return default


class MessageFields(TypedDict, total=False):
    """The optional columns of a new message; see ``ChatMessage``. A
    ``TypedDict`` so a misspelt keyword is a type error, not a runtime one."""

    model: str
    state: str
    untrusted: bool
    tool_call_id: str
    tool_name: str
    preview: str
    tool_ok: bool
    notice: ActionNotice


async def append_message(
    db: AsyncSession,
    conversation_id: str,
    role: str,
    content: str | None,
    **fields: Unpack[MessageFields],
) -> ChatMessage:
    """Add a message with the next ``seq``.

    The conversation row is locked first (``FOR UPDATE``), so a running turn
    and an Approve click appending at the same moment queue behind each
    other instead of both taking the same number.
    """
    conversation = await get_conversation(db, conversation_id, for_update=True)
    last = await db.scalar(
        select(func.max(ChatMessage.seq)).where(ChatMessage.conversation_id == conversation_id)
    )
    now = utcnow()
    notice = fields.pop("notice", None)
    message = ChatMessage(
        message_id=new_id(),
        conversation_id=conversation_id,
        seq=(last or 0) + 1,
        role=role,
        content=content,
        created_at=now,
        notice=None if notice is None else notice.model_dump(mode="json"),
        **fields,
    )
    db.add(message)
    conversation.updated_at = now
    await db.flush()
    await announce(db, conversation_id, message.message_id)
    return message


async def messages(db: AsyncSession, conversation_id: str) -> Sequence[ChatMessage]:
    rows = await db.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.seq)
    )
    return rows.all()


async def proposals(db: AsyncSession, conversation_id: str) -> Sequence[Proposal]:
    rows = await db.scalars(
        select(Proposal)
        .where(Proposal.conversation_id == conversation_id)
        .order_by(Proposal.created_at)
    )
    return rows.all()


async def pending_counts(db: AsyncSession, conversation_ids: Collection[str]) -> dict[str, int]:
    """How many proposals of each conversation still wait for a click, in
    one grouped query. A pending one past ``expires_at`` no longer counts:
    it stays ``pending`` until the expiry job runs, but nobody can approve
    it any more. Conversations with none are left out of the dict."""
    if not conversation_ids:
        return {}
    rows = await db.execute(
        select(Proposal.conversation_id, func.count())
        .where(
            Proposal.conversation_id.in_(conversation_ids),
            Proposal.status == ProposalStatus.PENDING.value,
            Proposal.expires_at > utcnow(),
        )
        .group_by(Proposal.conversation_id)
    )
    return {conversation_id: count for conversation_id, count in rows}


async def permission_requests(
    db: AsyncSession, proposal_ids: Collection[str]
) -> dict[str, tuple[str, datetime]]:
    """For each of these (answer_permission) proposals, the message and
    receive time of the newest ``PermissionRequest`` of the session and tool
    its payload names, received before the proposal was made: what it
    answers. One query; proposals with none are left out of the dict.

    The message is the event's as stored, so already redacted at ingest.
    Events keep no tool column, so the tool is the message's prefix: the
    reporter writes ``"Tool: input"``, or the bare tool name without an input
    (the format ``PermissionAsk.from_event`` parses back)."""
    if not proposal_ids:
        return {}
    tool = Proposal.payload["tool_name"].astext
    # A LATERAL subquery runs once per proposal row and may refer to it:
    # "the newest such event for this row's session, tool and time".
    asked = (
        select(Event.message, Event.received_at)
        .where(
            Event.session_id == Proposal.payload["session_id"].astext,
            Event.hook_event_name == "PermissionRequest",
            # starts_with, not LIKE: a tool name's `_` or `%` is no wildcard.
            # Case-sensitive, and the ": " keeps "Bashful" from matching "Bash".
            or_(Event.message == tool, func.starts_with(Event.message, tool + ": ")),
            Event.received_at <= Proposal.created_at,
        )
        .order_by(Event.received_at.desc())
        .limit(1)
        .lateral()
    )
    rows = await db.execute(
        select(Proposal.proposal_id, asked.c.message, asked.c.received_at)
        .join(asked, true())
        .where(Proposal.proposal_id.in_(proposal_ids))
    )
    return {proposal_id: (message, at) for proposal_id, message, at in rows}


async def announce(db: AsyncSession, conversation_id: str, message_id: str | None = None) -> None:
    """The global stream's ``chat`` kind: "this conversation changed", so a
    second tab re-reads it. Ids only; tokens never cross NOTIFY."""
    await notify(db, "chat", {"conversation_id": conversation_id, "message_id": message_id})
