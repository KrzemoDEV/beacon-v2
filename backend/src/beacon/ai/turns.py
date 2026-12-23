"""Chat turns in the database: the queue the worker takes them from, and the
events they report.

A turn is a row of ``chat_turns``. The app adds it (``start``, or
``continue_later`` after a decided proposal), a worker claims it
(``claim``) and reports what happens as numbered ``chat_turn_events``
(``report``, ``finish``). Any number of viewers read those events from any
position, so a browser tab is only ever a reader.

**A turn runs at most once.** A claimed turn is leased; when its worker dies
the lease runs out and ``end_lost`` marks it ``interrupted``. It is never
claimed again, unlike a job: its tool calls may already have had effects.
Every write of the worker is conditional on the turn still being ``running``
(``report``, ``finish``, and ``hold`` for its messages and actions), so a
worker that lost its lease cannot act behind that verdict.

Every function takes the caller's session and never commits. Leases use the
database's clock, which all processes share.
"""

from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, case, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai import store
from beacon.ai.endpoints import LOCAL, OPENROUTER, EndpointName
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.chat_turns import OPEN_TURN_STATUSES, TurnStatus
from beacon.errors import Conflict, NotFound
from beacon.ids import new_id
from beacon.models import ChatMessage, ChatTurn, ChatTurnEvent
from beacon.realtime.bus import notify

# A running turn's worker renews this about every second; past it, the worker is gone.
LEASE = timedelta(seconds=30)
# How long a finished turn's events stay, for a viewer that attaches late. The
# messages they became are kept with the conversation.
EVENT_RETENTION = timedelta(days=1)
# ``_add`` writes the "queued" status as the first event; the worker's follow.
QUEUED_EVENT_SEQ = 1

_LEASE_GONE = ChatTurn.lease_until < func.now()


@dataclass(frozen=True, slots=True)
class ClaimedTurn:
    turn_id: str
    conversation_id: str
    model: str


@dataclass(frozen=True, slots=True)
class NumberedEvent:
    """One event with its place in the turn, as it is stored."""

    seq: int
    kind: str
    data: dict[str, Any]


def is_open(turn: ChatTurn) -> bool:
    return turn.status in OPEN_TURN_STATUSES


async def _announce(db: AsyncSession, turn: ChatTurn) -> None:
    """Tell open panels the turn's status changed (a finished one is how the
    panel learns an answer is ready), and that the conversation did."""
    await notify(
        db,
        "chat_turn",
        {
            "conversation_id": turn.conversation_id,
            "turn_id": turn.turn_id,
            "status": turn.status,
        },
    )
    await store.announce(db, turn.conversation_id)


# --- adding a turn (the app) ----------------------------------------------------------


async def start(db: AsyncSession, conversation_id: str, model: str, content: str) -> ChatTurn:
    """Store the operator's message and queue the turn that answers it.

    Raises:
        Conflict: the conversation is archived, or has a turn queued or running.
    """
    # Locked first, so two requests at once cannot both find it free.
    conversation = await store.get_conversation(db, conversation_id, for_update=True)
    if conversation.archived_at is not None:
        raise Conflict("this conversation is archived")
    if await _has_turn(db, conversation_id, ChatTurn.status.in_(OPEN_TURN_STATUSES)):
        raise Conflict("this conversation is already answering; wait for it to finish")
    await store.append_message(db, conversation_id, "user", content)
    return await _add(db, conversation_id, model)


async def continue_later(db: AsyncSession, conversation_id: str, model: str) -> None:
    """Queue a turn with no new message, so the model reacts to a decided
    proposal. It waits for the conversation's running turn. One already queued
    reads the same history when it starts, so a second would add nothing; it
    takes ``model``, the conversation's choice now, since the history may not
    be meant for the one chosen before."""
    conversation = await store.get_conversation(db, conversation_id, for_update=True)
    if conversation.archived_at is not None:
        return
    queued = await db.scalar(
        update(ChatTurn)
        .where(ChatTurn.conversation_id == conversation_id, ChatTurn.status == TurnStatus.QUEUED)
        .values(model=model)
        .returning(ChatTurn.turn_id)
    )
    if queued is None:
        await _add(db, conversation_id, model)


async def _add(db: AsyncSession, conversation_id: str, model: str) -> ChatTurn:
    turn = ChatTurn(
        turn_id=new_id(),
        conversation_id=conversation_id,
        model=model,
        status=TurnStatus.QUEUED,
        created_at=utcnow(),
    )
    db.add(turn)
    await db.flush()
    queued = {"state": "queued", "detail": "waiting for a free slot"}
    await _store_events(db, turn.turn_id, [NumberedEvent(QUEUED_EVENT_SEQ, "status", queued)])
    await _announce(db, turn)
    return turn


# --- reading (the app) ------------------------------------------------------------------


async def _has_turn(db: AsyncSession, conversation_id: str, which: ColumnElement[bool]) -> bool:
    query = select(ChatTurn.turn_id).where(ChatTurn.conversation_id == conversation_id, which)
    return await db.scalar(query.limit(1)) is not None


async def is_running(db: AsyncSession, conversation_id: str) -> bool:
    return await _has_turn(db, conversation_id, ChatTurn.status == TurnStatus.RUNNING)


async def get(
    db: AsyncSession, conversation_id: str, turn_id: str, *, for_update: bool = False
) -> ChatTurn:
    query = select(ChatTurn).where(
        ChatTurn.turn_id == turn_id, ChatTurn.conversation_id == conversation_id
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    found = await db.scalar(query)
    if found is None:
        raise NotFound(f"no turn {turn_id!r} in this conversation")
    return found


async def current(db: AsyncSession, conversation_id: str) -> ChatTurn | None:
    """The turn a viewer cares about: the running one, else the queued one,
    else the newest finished one."""
    rank = case(
        (ChatTurn.status == TurnStatus.RUNNING, 0),
        (ChatTurn.status == TurnStatus.QUEUED, 1),
        else_=2,
    )
    found: ChatTurn | None = await db.scalar(
        select(ChatTurn)
        .where(ChatTurn.conversation_id == conversation_id)
        .order_by(rank, ChatTurn.created_at.desc(), ChatTurn.turn_id.desc())
        .limit(1)
    )
    return found


async def open_turns(db: AsyncSession, conversation_ids: Collection[str]) -> dict[str, ChatTurn]:
    """The open turn of each of these conversations, in one query: the running
    one, else the queued one. Conversations with none are left out."""
    if not conversation_ids:
        return {}
    rows = await db.scalars(
        select(ChatTurn).where(
            ChatTurn.conversation_id.in_(conversation_ids),
            ChatTurn.status.in_(OPEN_TURN_STATUSES),
        )
    )
    found: dict[str, ChatTurn] = {}
    for turn in rows:
        if turn.status == TurnStatus.RUNNING or turn.conversation_id not in found:
            found[turn.conversation_id] = turn
    return found


async def queue_positions(db: AsyncSession, settings: Settings) -> dict[str, int]:
    """The place in line of every queued turn, by turn id: 1 for the next turn
    of its endpoint to start."""
    ahead: Counter[EndpointName] = Counter()
    positions: dict[str, int] = {}
    for turn in await _queued(db):
        endpoint = settings.endpoint_of(turn.model)
        ahead[endpoint] += 1
        positions[turn.turn_id] = ahead[endpoint]
    return positions


async def error_kind(db: AsyncSession, turn: ChatTurn) -> str | None:
    """The ``kind`` of the ``error`` event a failed turn ended with; None for
    another ending, and once its events have been pruned."""
    if turn.status != TurnStatus.ERROR:
        return None
    kind: str | None = await db.scalar(
        select(ChatTurnEvent.data["kind"].astext)
        .where(ChatTurnEvent.turn_id == turn.turn_id, ChatTurnEvent.kind == "error")
        .order_by(ChatTurnEvent.seq.desc())
        .limit(1)
    )
    return kind


async def events_after(
    db: AsyncSession, turn_id: str, after: int, limit: int
) -> Sequence[ChatTurnEvent]:
    rows = await db.scalars(
        select(ChatTurnEvent)
        .where(ChatTurnEvent.turn_id == turn_id, ChatTurnEvent.seq > after)
        .order_by(ChatTurnEvent.seq)
        .limit(limit)
    )
    return rows.all()


# --- running a turn (the worker) ---------------------------------------------------------


async def _queued(db: AsyncSession) -> Sequence[ChatTurn]:
    """Every queued turn, oldest first: at most one per conversation."""
    rows = await db.scalars(
        select(ChatTurn)
        .where(ChatTurn.status == TurnStatus.QUEUED)
        .order_by(ChatTurn.created_at, ChatTurn.turn_id)
    )
    return rows.all()


async def _next(db: AsyncSession, settings: Settings) -> ChatTurn | None:
    """The oldest queued turn that may start now."""
    free: dict[EndpointName, int] = {
        LOCAL: settings.ai_max_running_turns,
        OPENROUTER: settings.openrouter_max_running_turns,
    }
    running = await db.execute(
        select(ChatTurn.conversation_id, ChatTurn.model).where(
            ChatTurn.status == TurnStatus.RUNNING
        )
    )
    busy = set()
    for conversation_id, model in running:
        busy.add(conversation_id)
        free[settings.endpoint_of(model)] -= 1
    for turn in await _queued(db):
        if turn.conversation_id not in busy and free[settings.endpoint_of(turn.model)] > 0:
            return turn
    return None


async def claim(db: AsyncSession, settings: Settings) -> ClaimedTurn | None:
    """Lease the oldest queued turn whose endpoint has a free slot and whose
    conversation has no turn running, or None."""
    if not await _queued(db):
        return None
    # One claim at a time, in any worker: the limits below are counts, which
    # two claims reading at once would both find free. Then everything is read
    # again, under the lock.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.chat_turns'), hashtext('claim'))")
    )
    await end_lost(db)  # a dead worker's turn must not hold a slot
    # Again after a None: a Stop may have ended that turn a moment ago.
    while (turn := await _next(db, settings)) is not None:
        if turn.model not in settings.ai_model_list:
            # Taken out of the settings while the turn waited. An unknown name
            # would count as local and send the history there.
            await _end_removed_model(db, turn)
            continue
        last_message = (
            select(func.coalesce(func.max(ChatMessage.seq), 0))
            .where(ChatMessage.conversation_id == turn.conversation_id)
            .scalar_subquery()
        )
        claimed = await db.scalar(
            update(ChatTurn)
            .where(ChatTurn.turn_id == turn.turn_id, ChatTurn.status == TurnStatus.QUEUED)
            .values(
                status=TurnStatus.RUNNING,
                started_at=func.now(),
                lease_until=func.now() + LEASE,
                start_seq=last_message,
            )
            .returning(ChatTurn)
            .execution_options(populate_existing=True)
        )
        if claimed is not None:
            await _announce(db, claimed)
            return ClaimedTurn(claimed.turn_id, claimed.conversation_id, claimed.model)
    return None


async def _store_events(db: AsyncSession, turn_id: str, events: Sequence[NumberedEvent]) -> None:
    if not events:
        return
    rows = [
        {"turn_id": turn_id, "seq": event.seq, "kind": event.kind, "data": event.data}
        for event in events
    ]
    # A batch repeated after a commit whose answer was lost adds nothing.
    await db.execute(insert(ChatTurnEvent).on_conflict_do_nothing(), rows)


async def hold(db: AsyncSession, turn_id: str) -> bool:
    """Whether the turn is still running, and if so keep it that way until the
    transaction ends: nobody can end it between this check and the commit."""
    held = await db.scalar(
        select(ChatTurn.turn_id)
        .where(ChatTurn.turn_id == turn_id, ChatTurn.status == TurnStatus.RUNNING)
        .with_for_update(read=True)
    )
    return held is not None


@dataclass(frozen=True, slots=True)
class Report:
    """What the worker learns each time it reports."""

    # False: the turn is no longer this worker's (it was ended as lost).
    held: bool
    stop_requested: bool = False


async def report(db: AsyncSession, turn_id: str, events: Sequence[NumberedEvent]) -> Report:
    """Store a running turn's new events, renew its lease, and read whether
    the operator asked to stop it: one statement guards all three."""
    row = (
        await db.execute(
            update(ChatTurn)
            .where(ChatTurn.turn_id == turn_id, ChatTurn.status == TurnStatus.RUNNING)
            .values(lease_until=func.now() + LEASE)
            .returning(ChatTurn.cancel_requested_at)
        )
    ).one_or_none()
    if row is None:
        return Report(held=False)
    await _store_events(db, turn_id, events)
    return Report(held=True, stop_requested=row.cancel_requested_at is not None)


async def finish(
    db: AsyncSession,
    turn_id: str,
    status: TurnStatus,
    events: Sequence[NumberedEvent],
    error: str | None = None,
) -> bool:
    """End a running turn with its last events, in one transaction: a viewer
    that sees it ended can read all of it. False if it was ended already."""
    turn = await db.scalar(
        update(ChatTurn)
        .where(ChatTurn.turn_id == turn_id, ChatTurn.status == TurnStatus.RUNNING)
        .values(status=status, finished_at=func.now(), lease_until=None, error=error)
        .returning(ChatTurn)
    )
    if turn is None:
        return False
    await _store_events(db, turn_id, events)
    await _announce(db, turn)
    return True


# --- ending a turn from outside its worker -------------------------------------------------


async def _end(
    db: AsyncSession, turn: ChatTurn, status: TurnStatus, detail: str, *, kind: str | None = None
) -> None:
    """End a turn no worker runs. The caller holds its row lock. ``kind`` is
    the last event's; the status, unless given."""
    turn.status = status
    turn.finished_at = utcnow()
    turn.lease_until = None
    turn.error = detail
    await db.flush()
    last = await db.scalar(
        select(func.max(ChatTurnEvent.seq)).where(ChatTurnEvent.turn_id == turn.turn_id)
    )
    event = NumberedEvent((last or 0) + 1, "error", {"kind": kind or status, "detail": detail})
    await _store_events(db, turn.turn_id, [event])
    await _announce(db, turn)


async def _end_removed_model(db: AsyncSession, queued: ChatTurn) -> None:
    turn = await get(db, queued.conversation_id, queued.turn_id, for_update=True)
    if turn.status == TurnStatus.QUEUED:
        detail = f"{turn.model} is no longer offered; pick another model and ask again"
        await _end(db, turn, TurnStatus.ERROR, detail, kind="ai_failed")


STOPPED = "stopped by the operator"
LOST = "the worker stopped before the answer was finished; it is not run again"
AI_OFF = "AI was switched off before the turn started"


async def stop(db: AsyncSession, conversation_id: str, turn_id: str) -> ChatTurn:
    """The operator's Stop. A queued turn ends here; a running one is asked
    to, and its worker ends it within about a second. Stopping a finished turn
    changes nothing (it may have finished as the button was pressed)."""
    turn = await get(db, conversation_id, turn_id, for_update=True)
    if not is_open(turn):
        return turn
    held = turn.status == TurnStatus.RUNNING and await db.scalar(
        select(ChatTurn.lease_until > func.now()).where(ChatTurn.turn_id == turn_id)
    )
    if not held:
        await _end(db, turn, TurnStatus.CANCELLED, STOPPED)
    elif turn.cancel_requested_at is None:
        turn.cancel_requested_at = utcnow()
        await db.flush()
    return turn


async def stop_all(db: AsyncSession, conversation_id: str) -> None:
    """Stop whatever the conversation still has queued or running."""
    open_ids = await db.scalars(
        select(ChatTurn.turn_id).where(
            ChatTurn.conversation_id == conversation_id, ChatTurn.status.in_(OPEN_TURN_STATUSES)
        )
    )
    for turn_id in open_ids.all():
        await stop(db, conversation_id, turn_id)


async def end_lost(db: AsyncSession) -> int:
    """Mark running turns whose worker is gone as ``interrupted``; how many.
    Their proposals stay as they are: pending ones still need a click."""
    lost = await db.scalars(
        select(ChatTurn)
        .where(ChatTurn.status == TurnStatus.RUNNING, _LEASE_GONE)
        .with_for_update(skip_locked=True)
    )
    rows = lost.all()
    for turn in rows:
        await _end(db, turn, TurnStatus.INTERRUPTED, LOST)
    return len(rows)


async def end_unrunnable(db: AsyncSession) -> None:
    """With AI switched off no worker takes turns: end the queued ones."""
    queued = await db.scalars(
        select(ChatTurn)
        .where(ChatTurn.status == TurnStatus.QUEUED)
        .with_for_update(skip_locked=True)
    )
    for turn in queued.all():
        await _end(db, turn, TurnStatus.INTERRUPTED, AI_OFF)


async def prune_events(db: AsyncSession, now: datetime) -> None:
    old = select(ChatTurn.turn_id).where(ChatTurn.finished_at < now - EVENT_RETENTION)
    await db.execute(delete(ChatTurnEvent).where(ChatTurnEvent.turn_id.in_(old)))
