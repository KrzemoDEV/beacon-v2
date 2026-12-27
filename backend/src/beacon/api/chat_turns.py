"""A chat turn as the panel sees it: its state, its event stream, and Stop.

The worker runs the turn (``ai/runner.py``); these routes only read what it
stored, or ask it to stop. So a stream can be opened late, twice, or again
after a reload, and closing it changes nothing for the turn.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Collection
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from beacon.ai import turns
from beacon.api.deps import CurrentLogin, CurrentUser, Db, HubDep, SettingsDep
from beacon.api.params import UrlText
from beacon.api.stream import HEARTBEAT_SECONDS, sse_frame
from beacon.auth import logins
from beacon.auth.cookies import Login
from beacon.config import Settings
from beacon.domain.chat_turns import TurnStatus
from beacon.hub import CLOSED, Hub, Message
from beacon.models import ChatTurn

router = APIRouter(
    prefix="/chat/conversations/{conversation_id}/turns",
    tags=["chat"],
    dependencies=[CurrentUser],
)

# How often an open stream looks for new events; the worker stores them about as often.
POLL_SECONDS = 0.25
BATCH = 500
# The largest event number the column holds.
MAX_SEQ = 2_147_483_647
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class TurnOut(BaseModel):
    turn_id: str
    status: TurnStatus
    model: str
    # 1 is the next to start on its endpoint; None once it has started.
    queue_position: int | None
    # Messages with a greater ``seq`` were written during this turn, so its
    # events tell the same story: show one or the other. None while queued.
    start_seq: int | None
    # Why it did not finish; None for a finished or open turn.
    error: str | None
    # The ``kind`` of a failed turn's last ``error`` event (``turn_timeout``,
    # ``ai_failed``, ...). None for any other turn, and a day after it ended,
    # when its events are gone.
    error_kind: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Stop was pressed and the worker has not ended the turn yet.
    stopping: bool


class OpenTurnOut(BaseModel):
    """A queued or running turn as the conversation list shows it."""

    status: TurnStatus
    # As in ``TurnOut``.
    queue_position: int | None
    started_at: datetime | None


async def open_turns_out(
    db: AsyncSession, settings: Settings, conversation_ids: Collection[str]
) -> dict[str, OpenTurnOut]:
    """By conversation; one with no open turn is left out. Two queries,
    however many conversations."""
    found = await turns.open_turns(db, conversation_ids)
    waiting = any(turn.status == TurnStatus.QUEUED for turn in found.values())
    positions = await turns.queue_positions(db, settings) if waiting else {}
    return {
        conversation_id: OpenTurnOut(
            status=TurnStatus(turn.status),
            queue_position=positions.get(turn.turn_id),
            started_at=turn.started_at,
        )
        for conversation_id, turn in found.items()
    }


async def turn_out(db: AsyncSession, settings: Settings, turn: ChatTurn) -> TurnOut:
    queued = turn.status == TurnStatus.QUEUED
    positions = await turns.queue_positions(db, settings) if queued else {}
    return TurnOut(
        turn_id=turn.turn_id,
        status=TurnStatus(turn.status),
        model=turn.model,
        queue_position=positions.get(turn.turn_id),
        start_seq=turn.start_seq,
        error=turn.error,
        error_kind=await turns.error_kind(db, turn),
        created_at=turn.created_at,
        started_at=turn.started_at,
        finished_at=turn.finished_at,
        stopping=turns.is_open(turn) and turn.cancel_requested_at is not None,
    )


def _logged_out(inbox: asyncio.Queue[Message]) -> bool:
    while not inbox.empty():
        if inbox.get_nowait() is CLOSED:
            return True
    return False


async def _frames(
    sessions: async_sessionmaker[AsyncSession],
    hub: Hub,
    login: Login,
    conversation_id: str,
    turn_id: str,
    after: int,
) -> AsyncIterator[str]:
    """The turn's events after number ``after``, then the new ones as they are
    stored, until the turn has ended. Each carries its number as the SSE id."""
    sent_at = time.monotonic()
    # Subscribed only to hear that this login logs out. One that did so between
    # the request's check and here is not told, hence the second check.
    with hub.subscribe(login.id) as inbox:
        async with sessions() as db:
            if await logins.is_revoked(db, login):
                return
        while not _logged_out(inbox):
            async with sessions() as db:
                # The status first: a turn ends in the same transaction as its
                # last events, so if it has ended, the read below sees them all.
                turn = await turns.get(db, conversation_id, turn_id)
                events = await turns.events_after(db, turn_id, after, BATCH)
            for event in events:
                yield sse_frame(event.kind, event.data, event_id=event.seq)
                after = event.seq
                sent_at = time.monotonic()
            if len(events) == BATCH:
                continue
            if not turns.is_open(turn):
                return
            if time.monotonic() - sent_at > HEARTBEAT_SECONDS:
                # A comment: keeps proxies from closing a silent stream.
                yield ": waiting\n\n"
                sent_at = time.monotonic()
            await asyncio.sleep(POLL_SECONDS)


def stream_turn(
    request: Request, hub: Hub, login: Login, conversation_id: str, turn_id: str, after: int = 0
) -> StreamingResponse:
    """The response that follows a turn. End the request's transaction first:
    the stream may stay open for as long as the turn runs. (It takes ids, not
    the row: a rollback expires the row's values.)"""
    sessions = request.app.state.session_factory
    return StreamingResponse(
        _frames(sessions, hub, login, conversation_id, turn_id, after),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


Position = Annotated[int, Query(ge=0, le=MAX_SEQ)]
LastEventId = Annotated[int | None, Header(alias="Last-Event-ID", ge=0, le=MAX_SEQ)]


@router.get(
    "/{turn_id}/stream",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "The turn, as SSE."},
        204: {"description": "The turn has ended and there is nothing after that position."},
    },
)
async def follow_turn(
    conversation_id: UrlText,
    turn_id: UrlText,
    request: Request,
    db: Db,
    hub: HubDep,
    login: CurrentLogin,
    after: Position = 0,
    last_event_id: LastEventId = None,
) -> Response:
    """Attach to a turn: its events after ``after`` (or after the
    ``Last-Event-ID`` header, which a reconnecting ``EventSource`` sends and
    which wins), then the live ones. 204 tells an ``EventSource`` to stop
    reconnecting. Events are kept for a day after the turn ends; its messages
    stay in the conversation."""
    position = after if last_event_id is None else last_event_id
    turn = await turns.get(db, conversation_id, turn_id)
    ended = not turns.is_open(turn)
    nothing_left = ended and not await turns.events_after(db, turn_id, position, 1)
    await db.rollback()
    if nothing_left:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return stream_turn(request, hub, login, conversation_id, turn_id, position)


@router.post("/{turn_id}/stop", response_model=TurnOut)
async def stop_turn(
    conversation_id: UrlText, turn_id: UrlText, db: Db, settings: SettingsDep
) -> TurnOut:
    """Stop a turn. A queued one is cancelled at once; a running one says
    ``stopping`` until the worker has closed the request to the model, within
    about a second. A finished turn is returned as it is."""
    turn = await turns.stop(db, conversation_id, turn_id)
    out = await turn_out(db, settings, turn)
    await db.commit()
    return out
