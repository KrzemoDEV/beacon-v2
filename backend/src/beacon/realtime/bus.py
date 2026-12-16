"""Live updates through Postgres: ``NOTIFY`` to publish, ``LISTEN`` to receive.

Before this, only the app process could tell open panels about a change
(``hub.publish`` in memory). The worker is a separate process, so it could
not. Now every publisher, in either process, calls ``notify()``, and the app
runs one ``Listener`` that receives every notification and hands it to its
in-memory hub, which fans it out to the SSE connections.

Three properties worth knowing:

* **Delivered on commit, never before.** ``pg_notify`` runs inside the
  caller's transaction; Postgres sends it only if that transaction commits.
  A rolled-back change is never announced. (The rule ``events.py`` followed
  by hand, now enforced by the database.)
* **At most once.** A notification sent while the listener is reconnecting
  is lost. So after every reconnect the listener publishes ``resync``, and
  panels reload what they show.
* **Small.** Postgres rejects a payload of 8,000 bytes or more. A bigger message is
  sent as ``{"type": kind, "ref": id}`` and the listener re-reads it with
  the kind's registered *rehydrator*.

A kind may also have a *follower*: a message the listener computes once and publishes after
a batch of that kind (the session counts that go with a ``session`` frame), so no panel has
to ask for it and a burst of changes costs one computation, not one per change or per panel.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import asyncpg
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from beacon.config import Settings
from beacon.hub import Hub, Message
from beacon.registry import Registry

log = logging.getLogger(__name__)

CHANNEL = "beacon_events"
# Wakes the app process that holds a machine agent's socket (PLAN-004 §2.5).
AGENT_DISPATCH_CHANNEL = "beacon_agent_dispatch"
# Postgres requires a NOTIFY payload strictly shorter than 8000 bytes, so the
# largest one that can travel inline is 7999.
MAX_PAYLOAD_BYTES = 7999

Rehydrator = Callable[[AsyncSession, str, Settings], Awaitable[Message | None]]
rehydrators: Registry[str, Rehydrator] = Registry("rehydrator of kind")

Follower = Callable[[AsyncSession, Settings], Awaitable[Message]]
followers: Registry[str, Follower] = Registry("follower of kind")


def rehydrator(kind: str) -> Callable[[Rehydrator], Rehydrator]:
    """Register how to rebuild a ``kind`` message from its ref, for messages
    too big to travel in a notification."""

    def decorator(fn: Rehydrator) -> Rehydrator:
        return rehydrators.add(kind, fn)

    return decorator


def follower(kind: str) -> Callable[[Follower], Follower]:
    """Register the message to publish after messages of ``kind``: it is built from the database
    once per batch, after the change is committed (a notification is delivered only then)."""

    def decorator(fn: Follower) -> Follower:
        return followers.add(kind, fn)

    return decorator


def encode(kind: str, payload: dict[str, Any], ref: str | None = None) -> str:
    data = json.dumps({"type": kind, **payload}, separators=(",", ":"), default=str)
    if len(data.encode()) <= MAX_PAYLOAD_BYTES:
        return data
    if ref is None:
        raise ValueError(f"{kind} message is over {MAX_PAYLOAD_BYTES} bytes and has no ref")
    return json.dumps({"type": kind, "ref": ref}, separators=(",", ":"))


async def notify(
    db: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    ref: str | None = None,
    channel: str = CHANNEL,
) -> None:
    """Announce a change to every open panel, once ``db``'s transaction
    commits. ``ref`` identifies the row, in case the message is too big."""
    await db.execute(
        text("SELECT pg_notify(:channel, :data)"),
        {"channel": channel, "data": encode(kind, payload, ref)},
    )


async def notify_ref(db: AsyncSession, kind: str, ref: str, *, channel: str = CHANNEL) -> None:
    """Announce that row ``ref`` of ``kind`` changed, without building it here.

    Sends the same ``{"type": kind, "ref": id}`` message a too-big payload
    falls back to, so the listener rebuilds it with the kind's rehydrator.
    Useful for callers (like the project service) that know a row changed
    but should not know how a panel renders it.
    """
    data = json.dumps({"type": kind, "ref": ref}, separators=(",", ":"))
    await db.execute(text("SELECT pg_notify(:channel, :data)"), {"channel": channel, "data": data})


def asyncpg_dsn(database_url: str) -> str:
    """``postgresql+asyncpg://…`` (SQLAlchemy's form) -> ``postgresql://…``
    (what asyncpg itself accepts)."""
    url = make_url(database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


class Listener:
    """One raw asyncpg connection, held open, LISTENing on ``CHANNEL``.

    Not a pooled SQLAlchemy connection: LISTEN belongs to one connection for
    as long as it lives, and a pool would hand that connection to other
    work.
    """

    def __init__(
        self,
        database_url: str,
        hub: Hub,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        channel: str = CHANNEL,
        check_seconds: float = 30.0,
        follow_seconds: float = 0.5,
    ) -> None:
        self.dsn = asyncpg_dsn(database_url)
        self.hub = hub
        self.sessions = sessions
        self.settings = settings
        self.channel = channel
        self.check_seconds = check_seconds
        # The least time between two runs of one follower: changes that arrive in between
        # are answered by one run after it.
        self.follow_seconds = follow_seconds
        self.connection: asyncpg.Connection | None = None
        self.connected = asyncio.Event()
        # Strong references to rehydration tasks: asyncio keeps only weak
        # ones, and a task nobody references can be garbage-collected
        # before it finishes.
        self._tasks: set[asyncio.Task[None]] = set()
        # The kinds whose follower is running or waiting out its interval, and those that
        # changed again meanwhile.
        self._following: set[str] = set()
        self._changed: set[str] = set()
        self._follow_tasks: set[asyncio.Task[None]] = set()

    def _on_notification(self, connection: object, pid: int, channel: str, payload: str) -> None:
        # asyncpg calls this in the event loop's own thread, synchronously:
        # publishing is non-blocking, rehydrating needs the database, so it
        # goes into a task.
        try:
            message = json.loads(payload)
        except ValueError:
            log.warning("ignoring a malformed notification on %s", channel)
            return
        if not isinstance(message, dict):
            return
        if "ref" in message and len(message) == 2:
            self._spawn(self._rehydrate(message), self._tasks)
            return
        self._publish(message)

    def _spawn(self, work: Coroutine[Any, Any, None], tasks: set[asyncio.Task[None]]) -> None:
        task = asyncio.get_running_loop().create_task(work)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def _publish(self, message: Message) -> None:
        self.hub.publish(message)
        kind = str(message.get("type"))
        if kind in followers:
            if kind in self._following:
                self._changed.add(kind)
            else:
                self._following.add(kind)
                self._spawn(self._follow(kind), self._follow_tasks)

    async def _follow(self, kind: str) -> None:
        """Publish ``kind``'s follower message now, and once more after ``follow_seconds`` if
        another message of the kind arrived since the last run started."""
        try:
            while True:
                self._changed.discard(kind)
                try:
                    async with self.sessions() as db:
                        message = await followers[kind](db, self.settings)
                except Exception:
                    # Nobody awaits this task; the next change tries again.
                    log.exception("cannot build the follower of a %s message", kind)
                else:
                    self.hub.publish(message)
                await asyncio.sleep(self.follow_seconds)
                if kind not in self._changed:
                    return
        finally:
            self._following.discard(kind)

    async def _rehydrate(self, message: Message) -> None:
        fn = rehydrators.get(str(message.get("type")))
        if fn is None:
            log.warning("no rehydrator for %s", message.get("type"))
            return
        try:
            async with self.sessions() as db:
                full = await fn(db, str(message["ref"]), self.settings)
        except Exception:
            # Nobody awaits this task, so an exception would vanish silently.
            log.exception("cannot rehydrate a %s notification", message.get("type"))
            return
        if full is not None:
            self._publish(full)

    def on_reconnected(self) -> None:
        """Called after every successful reconnect (not the first connect).
        Anything sent while we were away is lost, so tell panels to reload."""
        self.hub.publish({"type": "resync"})

    async def _hold(self, connection: asyncpg.Connection) -> None:
        """Return when the connection is gone: either asyncpg says it was
        terminated, or a periodic ``SELECT 1`` fails."""
        lost = asyncio.Event()
        connection.add_termination_listener(lambda _: lost.set())
        while not lost.is_set():
            try:
                await asyncio.wait_for(lost.wait(), timeout=self.check_seconds)
            except TimeoutError:
                try:
                    await connection.fetchval("SELECT 1", timeout=5)
                except Exception:
                    return

    async def run(self) -> None:
        """Listen forever, reconnecting with backoff. Cancel the task to stop."""
        try:
            await self._listen()
        finally:
            await self._stop_work()

    async def _stop_work(self) -> None:
        """End the rehydrations and follower runs still going, and wait until they have let go
        of their database sessions: the app disposes its engine right after, and a connection
        still checked out then is never closed (the garbage collector reports it later)."""
        work = [*self._tasks, *self._follow_tasks]
        for task in work:
            task.cancel()
        await asyncio.gather(*work, return_exceptions=True)

    async def _listen(self) -> None:
        delay = 1.0
        first = True
        while True:
            try:
                connection = await asyncpg.connect(self.dsn)
            except Exception as exc:
                log.warning("LISTEN connection failed (%s); retrying in %.0f s", exc, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            failed = False
            try:
                await connection.add_listener(self.channel, self._on_notification)
                self.connection = connection
                self.connected.set()
                delay = 1.0
                # ``first`` flips only after a *successful* listen. A failed
                # first attempt therefore sends no resync (nothing was ever
                # delivered, so nothing was missed), while any failure after
                # a successful listen still sends one on the next success.
                if not first:
                    self.on_reconnected()
                first = False
                await self._hold(connection)
                log.warning("LISTEN connection lost; reconnecting")
            except Exception as exc:
                # Without this, one failure here would end the task for good
                # and nobody would notice until shutdown.
                log.warning("LISTEN failed (%s); retrying in %.0f s", exc, delay)
                failed = True
            finally:
                self.connected.clear()
                self.connection = None
                # terminate() is synchronous and cannot fail or time out, unlike
                # close(), which re-raises when a graceful close does not work
                # (e.g. a half-open TCP connection).
                connection.terminate()
            if failed:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
