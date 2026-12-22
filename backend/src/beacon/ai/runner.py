"""The worker's chat lane: it runs the queued turns.

The lane works beside the worker's job loop, not inside it: that loop runs one
job at a time, and a turn may take half an hour. No browser is involved. A
turn's events go to the database (``ai/turns.py``), where any number of tabs
read them, so closing one ends nothing.

Each turn is two asyncio tasks. The *producer* runs the tool loop
(``ai/loop.run_turn``) and puts its events in a queue. The *pump*
(``_execute``) empties that queue into the database several times a second,
renews the turn's lease, and watches for the reasons to stop: the operator's
Stop, the wall-clock limit, the worker shutting down, a lost lease. To stop,
it sets the loop's ``cancel`` event, which closes the request to the model.
"""

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from beacon.ai import turns
from beacon.ai.client import AiClient
from beacon.ai.loop import TurnCancelled, TurnEvent, TurnState, run_turn
from beacon.config import Settings
from beacon.domain.chat_turns import TurnStatus

log = logging.getLogger(__name__)

# How often the lane looks for a queued turn.
POLL_SECONDS = 0.5
# How often a turn's new events are stored. Text deltas that arrive between
# two writes become one event, so an answer is not a row per token.
FLUSH_SECONDS = 0.25
# The longest a silent turn goes without renewing its lease and looking for a Stop.
REPORT_SECONDS = 1.0
# A turn told to stop gets this long to end by itself (a tool call may be
# running) before it is cancelled. Under the worker's stop_grace_period.
STOP_GRACE_SECONDS = 10.0
FINISH_ATTEMPTS = 3
# Status events that end a turn: the model could not be asked.
_FAILED_STATES = frozenset({"offline", "unconfigured"})


@dataclass(frozen=True, slots=True)
class _Stop:
    """Why a turn is ended before the model finished, and how it is recorded."""

    status: TurnStatus
    kind: str
    detail: str


_BY_OPERATOR = _Stop(TurnStatus.CANCELLED, "cancelled", turns.STOPPED)
_BY_SHUTDOWN = _Stop(TurnStatus.INTERRUPTED, "interrupted", turns.LOST)
_CRASHED = _Stop(TurnStatus.ERROR, "ai_failed", "Beacon failed; see its log")


@dataclass
class _Outbox:
    """The events not stored yet, numbered in the order they happened."""

    queue: asyncio.Queue[TurnEvent] = field(default_factory=asyncio.Queue)
    waiting: list[turns.NumberedEvent] = field(default_factory=list)
    last: TurnEvent | None = None
    next_seq: int = turns.QUEUED_EVENT_SEQ + 1

    def collect(self) -> None:
        """Number what the producer has queued, joining neighbouring deltas."""
        text: list[str] = []
        while not self.queue.empty():
            event = self.last = self.queue.get_nowait()
            if event.kind == "delta":
                text.append(event.data["text"])
                continue
            self._add_text(text)
            self.add(event)
        self._add_text(text)

    def _add_text(self, text: list[str]) -> None:
        if text:
            self.add(TurnEvent("delta", {"text": "".join(text)}))
            text.clear()

    def add(self, event: TurnEvent) -> None:
        self.waiting.append(turns.NumberedEvent(self.next_seq, event.kind, event.data))
        self.next_seq += 1


class TurnLane:
    """One per worker process. Several may share a database: the limits on
    running turns are counted there."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        ai: AiClient,
        settings: Settings,
        stopping: asyncio.Event,
    ) -> None:
        self.sessions = sessions
        self.ai = ai
        self.settings = settings
        # The worker's own stop event: no new turn, and the running ones end.
        self.stopping = stopping
        # asyncio keeps only weak references to tasks, so a task nobody holds
        # can be garbage-collected mid-run.
        self._tasks: set[asyncio.Task[None]] = set()

    async def run(self) -> None:
        """Run turns until the worker stops, then end those still running."""
        while not self.stopping.is_set():
            try:
                while not self.stopping.is_set() and await self._start_next():
                    pass
            except Exception:
                # A database blip must not end the lane; try again soon.
                log.exception("cannot take the next chat turn")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), timeout=POLL_SECONDS)
        await asyncio.gather(*self._tasks)

    async def _start_next(self) -> bool:
        async with self.sessions() as db:
            claimed = await turns.claim(db, self.settings)
            if self.stopping.is_set():
                return False  # not committed: still queued, for the next worker
            await db.commit()
        if claimed is None:
            return False
        task = asyncio.create_task(self._run(claimed))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _run(self, turn: turns.ClaimedTurn) -> None:
        try:
            await self._execute(turn)
        except Exception:
            # Its lease runs out and the turn is marked interrupted.
            log.exception("chat turn %s was given up", turn.turn_id)

    async def _execute(self, turn: turns.ClaimedTurn) -> None:
        state = TurnState(
            turn_id=turn.turn_id,
            conversation_id=turn.conversation_id,
            model=turn.model,
            settings=self.settings,
            session_factory=self.sessions,
            ai=self.ai,
        )
        outbox = _Outbox()
        producer = asyncio.create_task(_produce(state, outbox.queue))
        try:
            stop = await self._pump(turn, state, outbox, producer)
        finally:
            producer.cancel()
            await asyncio.wait({producer})
        outbox.collect()
        await self._finish(turn, outbox, stop)

    async def _pump(
        self,
        turn: turns.ClaimedTurn,
        state: TurnState,
        outbox: _Outbox,
        producer: asyncio.Task[None],
    ) -> _Stop | None:
        """Store events until the producer ends; why it was stopped, if it was."""
        started = reported = time.monotonic()
        stop: _Stop | None = None
        stopped_at = 0.0
        while True:
            await asyncio.wait({producer}, timeout=FLUSH_SECONDS)
            if producer.done():
                return stop
            outbox.collect()
            now = time.monotonic()
            told: turns.Report | None = None
            if outbox.waiting or now - reported >= REPORT_SECONDS:
                told = await self._report(turn, outbox)
                reported = now
            if stop is None:
                stop = self._why_stop(told, now - started)
                if stop is not None:
                    state.cancel.set()
                    stopped_at = now
            elif now - stopped_at > STOP_GRACE_SECONDS:
                return stop

    def _why_stop(self, told: turns.Report | None, running_seconds: float) -> _Stop | None:
        if told is not None and not told.held:
            return _BY_SHUTDOWN  # ended as lost already: ``finish`` will change nothing
        if told is not None and told.stop_requested:
            return _BY_OPERATOR
        if self.stopping.is_set():
            return _BY_SHUTDOWN
        limit = self.settings.ai_turn_timeout_seconds
        if running_seconds > limit:
            detail = f"stopped after {limit} s, the longest a turn may run"
            return _Stop(TurnStatus.ERROR, "turn_timeout", detail)
        return None

    async def _report(self, turn: turns.ClaimedTurn, outbox: _Outbox) -> turns.Report | None:
        """None when the database did not take it: the events keep their
        numbers and go with the next report."""
        try:
            async with self.sessions() as db:
                told = await turns.report(db, turn.turn_id, outbox.waiting)
                await db.commit()
        except Exception:
            log.warning("cannot store the events of chat turn %s", turn.turn_id, exc_info=True)
            return None
        outbox.waiting.clear()
        return told

    async def _finish(self, turn: turns.ClaimedTurn, outbox: _Outbox, stop: _Stop | None) -> None:
        status, error = _ending(outbox.last)
        if status is None:
            # The loop ended without saying how: it was stopped (or cancelled).
            stop = stop or _CRASHED
            status, error = stop.status, stop.detail
            outbox.add(TurnEvent("error", {"kind": stop.kind, "detail": stop.detail}))
        for attempt in range(1, FINISH_ATTEMPTS + 1):
            try:
                async with self.sessions() as db:
                    ended = await turns.finish(db, turn.turn_id, status, outbox.waiting, error)
                    await db.commit()
            except Exception:
                if attempt == FINISH_ATTEMPTS:
                    raise
                log.warning("cannot end chat turn %s yet", turn.turn_id, exc_info=True)
                await asyncio.sleep(REPORT_SECONDS)
                continue
            if not ended:
                log.warning("chat turn %s had already been ended as lost", turn.turn_id)
            return


async def _produce(state: TurnState, queue: asyncio.Queue[TurnEvent]) -> None:
    try:
        async for event in run_turn(state):
            queue.put_nowait(event)
    except TurnCancelled:
        log.warning("chat turn %s was ended while it ran", state.turn_id)
    except Exception:
        log.exception("chat turn in %s failed", state.conversation_id)
        queue.put_nowait(TurnEvent("error", {"kind": _CRASHED.kind, "detail": _CRASHED.detail}))


def _ending(last: TurnEvent | None) -> tuple[TurnStatus | None, str | None]:
    """How the loop's last event says the turn ended, with the reason of a
    failure; (None, None) when it is not an ending."""
    if last is None:
        return None, None
    if last.kind == "done":
        return TurnStatus.DONE, None
    if last.kind == "error" or last.data.get("state") in _FAILED_STATES:
        return TurnStatus.ERROR, last.data["detail"]
    return None, None
