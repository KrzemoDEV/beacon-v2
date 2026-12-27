"""The chat: conversations, their messages and proposals.

Human only, like every other panel route. ``DELETE`` archives (the
conversation is part of the audit trail of the proposals it made); the rows
themselves are only ever removed by deleting them in SQL, which cascades.
"""

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select

from beacon.ai import roles, store, turns
from beacon.ai.notices import ActionNotice
from beacon.ai.schemas import ProposalOut, cards
from beacon.api.chat_turns import (
    SSE_HEADERS,
    OpenTurnOut,
    TurnOut,
    open_turns_out,
    stream_turn,
    turn_out,
)
from beacon.api.deps import CurrentLogin, CurrentUser, Db, HubDep, SettingsDep
from beacon.api.params import UrlText
from beacon.api.stream import sse_frame
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Unprocessable
from beacon.models import ChatMessage, Conversation

router = APIRouter(prefix="/chat", tags=["chat"], dependencies=[CurrentUser])

MAX_TITLE = 200
MAX_MESSAGE = 8_000


class ConversationOut(BaseModel):
    conversation_id: str
    title: str
    # None: the default model (BEACON_AI_MODEL).
    model: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    # Proposals still waiting for Approve / Reject (pending and not expired).
    pending_proposals: int
    # Its running turn, else its queued one. None when it is not answering.
    open_turn: OpenTurnOut | None

    @classmethod
    def build(
        cls, row: Conversation, pending_proposals: int, open_turn: OpenTurnOut | None
    ) -> "ConversationOut":
        return cls(
            conversation_id=row.conversation_id,
            title=row.title,
            model=row.model,
            created_at=row.created_at,
            updated_at=row.updated_at,
            archived_at=row.archived_at,
            pending_proposals=pending_proposals,
            open_turn=open_turn,
        )


class MessageOut(BaseModel):
    message_id: str
    seq: int
    role: str
    content: str | None
    tool_calls: list[dict[str, Any]] | None
    tool_call_id: str | None
    tool_name: str | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    # The content carries fenced session text.
    untrusted: bool
    state: str
    # A tool message: the server's one-line summary of the result (plain
    # text, may quote an error message) and whether the tool answered.
    # None on other roles and on tool messages stored before they existed.
    preview: str | None
    tool_ok: bool | None
    # An action_result message: the proposal's outcome as Beacon wrote it
    # (never model output). None on other roles and on notices stored before
    # it existed; the content is what the model was told.
    notice: ActionNotice | None
    created_at: datetime

    @classmethod
    def build(cls, row: ChatMessage) -> "MessageOut":
        return cls(
            message_id=row.message_id,
            seq=row.seq,
            role=row.role,
            content=row.content,
            tool_calls=row.tool_calls,
            tool_call_id=row.tool_call_id,
            tool_name=row.tool_name,
            model=row.model,
            prompt_tokens=row.prompt_tokens,
            completion_tokens=row.completion_tokens,
            untrusted=row.untrusted,
            state=row.state,
            preview=row.preview,
            tool_ok=row.tool_ok,
            notice=None if row.notice is None else ActionNotice.model_validate(row.notice),
            created_at=row.created_at,
        )


class ConversationDetail(ConversationOut):
    # A turn is queued or running (started in any tab, or the follow-up after
    # an Approve click): its answer is still to come.
    answering: bool
    # That turn, else the last one that ended. None before the first.
    turn: TurnOut | None
    messages: list[MessageOut]
    proposals: list[ProposalOut]


class ConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(max_length=MAX_TITLE)] | None = None
    model: Annotated[str, Field(max_length=200)] | None = None


def check_model(settings: Settings, model: str | None) -> None:
    """A conversation may only switch to a model the operator offered."""
    if model is not None and model not in settings.ai_model_list:
        offered = ", ".join(settings.ai_model_list) or "none: AI is not configured"
        raise Unprocessable(
            f"model {model!r} is not offered (BEACON_AI_MODELS, BEACON_OPENROUTER_MODELS: "
            f"{offered})"
        )


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    db: Db,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[AwareDatetime | None, Query()] = None,
) -> list[ConversationOut]:
    """Newest activity first, archived ones left out. ``before`` (an
    ``updated_at``) pages further back."""
    query = select(Conversation).where(Conversation.archived_at.is_(None))
    if before is not None:
        query = query.where(Conversation.updated_at < before)
    rows = (await db.scalars(query.order_by(Conversation.updated_at.desc()).limit(limit))).all()
    ids = [row.conversation_id for row in rows]
    pending = await store.pending_counts(db, ids)
    answering = await open_turns_out(db, settings, ids)
    return [
        ConversationOut.build(
            row, pending.get(row.conversation_id, 0), answering.get(row.conversation_id)
        )
        for row in rows
    ]


@router.post("/conversations", response_model=ConversationOut, status_code=201)
async def create_conversation(
    body: ConversationIn, db: Db, settings: SettingsDep
) -> ConversationOut:
    check_model(settings, body.model)
    row = await store.create_conversation(db, body.title, body.model)
    await db.commit()
    # A conversation created a moment ago has proposed and been asked nothing yet.
    return ConversationOut.build(row, pending_proposals=0, open_turn=None)


async def _summary(db: Db, settings: Settings, row: Conversation) -> ConversationOut:
    cid = row.conversation_id
    pending = await store.pending_counts(db, [cid])
    answering = await open_turns_out(db, settings, [cid])
    return ConversationOut.build(row, pending.get(cid, 0), answering.get(cid))


async def detail(db: Db, settings: Settings, conversation_id: str) -> ConversationDetail:
    row = await store.get_conversation(db, conversation_id)
    # Before the messages: a turn read as ended has stored all of its own.
    turn = await turns.current(db, conversation_id)
    messages = await store.messages(db, conversation_id)
    proposals = await store.proposals(db, conversation_id)
    return ConversationDetail(
        **(await _summary(db, settings, row)).model_dump(),
        answering=turn is not None and turns.is_open(turn),
        turn=None if turn is None else await turn_out(db, settings, turn),
        messages=[MessageOut.build(m) for m in messages],
        proposals=await cards(db, proposals),
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: UrlText, db: Db, settings: SettingsDep
) -> ConversationDetail:
    return await detail(db, settings, conversation_id)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    conversation_id: UrlText, body: ConversationIn, db: Db, settings: SettingsDep
) -> ConversationOut:
    """Rename, or switch the model. Only the fields present change;
    ``"model": null`` goes back to the default."""
    row = await store.get_conversation(db, conversation_id, for_update=True)
    fields = body.model_fields_set
    if "title" in fields:
        row.title = (body.title or "").strip() or store.DEFAULT_TITLE
    if "model" in fields:
        check_model(settings, body.model)
        row.model = body.model
    row.updated_at = utcnow()
    await store.announce(db, conversation_id)
    summary = await _summary(db, settings, row)
    await db.commit()
    return summary


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Annotated[UrlText, Field(min_length=1, max_length=MAX_MESSAGE)]


async def _single(event: str, data: dict[str, Any]) -> AsyncIterator[str]:
    yield sse_frame(event, data)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "The turn, as SSE."},
        409: {"description": "A turn is already queued or running in this conversation."},
    },
)
async def post_message(
    conversation_id: UrlText,
    body: MessageIn,
    request: Request,
    db: Db,
    settings: SettingsDep,
    hub: HubDep,
    login: CurrentLogin,
) -> StreamingResponse:
    """Send a message; the answer streams back as Server-Sent Events:
    ``status``, ``delta``, ``tool_call``, ``tool_result``, ``proposal``,
    ``done``, ``error``. Read it with ``fetch`` (EventSource cannot POST).

    The worker runs the turn; this response only follows it. Closing it ends
    nothing: ``GET .../turns/{turn_id}/stream`` attaches again."""
    conversation = await store.get_conversation(db, conversation_id)
    if not settings.ai_enabled:
        detail = "AI is not configured (BEACON_AI_BASE_URL is not set)"
        return StreamingResponse(
            _single("status", {"state": "unconfigured", "detail": detail}),
            media_type="text/event-stream",
            headers=SSE_HEADERS,
        )
    model = store.model_for(conversation, settings, await roles.orchestrator_model(db, settings))
    turn = await turns.start(db, conversation_id, model, body.content)
    await db.commit()
    return stream_turn(request, hub, login, conversation_id, turn.turn_id)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def archive_conversation(conversation_id: UrlText, db: Db) -> None:
    """Also stops its queued or running turn: nobody would see the answer."""
    row = await store.get_conversation(db, conversation_id, for_update=True)
    if row.archived_at is None:
        row.archived_at = utcnow()
        await turns.stop_all(db, conversation_id)
        await store.announce(db, conversation_id)
    await db.commit()
