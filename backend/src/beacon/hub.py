"""In-process fan-out of live updates to connected panels.

Each open panel (one SSE connection) gets its own bounded queue. Publishing
never waits: a slow or stuck browser whose queue overflows has it replaced by
a single ``resync`` message, and never slows down event ingestion. Dropping
messages is safe only because of that ``resync``: the panel reloads the whole
list on it (and whenever its stream reconnects).

Nothing in Beacon publishes here directly any more: changes are announced
with ``realtime.bus.notify`` (Postgres NOTIFY), from the app or the worker,
and the app's one ``Listener`` publishes what it receives into this hub.

A stream belongs to one login (the nonce in its cookie). Logging out ends that
login's streams at once (``end_login``): logout is handled by the app process,
which is also the one process that holds the streams.
"""

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

Message = dict[str, Any]

# The last message of a stream whose login ended. Recognised by identity
# (``message is CLOSED``), so no notification, whatever it says, can pass for it.
CLOSED: Message = {"type": "closed"}


class Hub:
    def __init__(self, queue_size: int = 256) -> None:
        self._queue_size = queue_size
        # Each subscriber's queue, and the login it was opened by (None: no login).
        self._subscribers: dict[asyncio.Queue[Message], str | None] = {}

    def __len__(self) -> int:
        return len(self._subscribers)

    # @contextmanager turns a generator into a `with` block: the code before
    # `yield` runs on entry, the `finally` on exit, even if the client
    # disconnects with an exception. That guarantees the queue is removed.
    @contextmanager
    def subscribe(self, login: str | None = None) -> Generator[asyncio.Queue[Message]]:
        queue: asyncio.Queue[Message] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers[queue] = login
        try:
            yield queue
        finally:
            self._subscribers.pop(queue, None)

    def publish(self, message: Message) -> None:
        for queue in self._subscribers:
            if queue.full():
                # The panel is too slow. Dropping just the oldest message could
                # lose the only update of some session, so drop them all and
                # leave one `resync`: the panel reloads everything, which
                # makes this message redundant too, so it is not queued.
                _empty(queue)
                queue.put_nowait({"type": "resync"})
                continue
            queue.put_nowait(message)

    def end_login(self, login: str) -> None:
        """Logout: each stream of ``login`` gets ``CLOSED`` instead of what it
        had queued, and nothing after it."""
        ended = [queue for queue, owner in self._subscribers.items() if owner == login]
        for queue in ended:
            del self._subscribers[queue]
            _empty(queue)
            queue.put_nowait(CLOSED)


def _empty(queue: asyncio.Queue[Message]) -> None:
    while not queue.empty():
        queue.get_nowait()
