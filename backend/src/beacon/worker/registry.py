"""What the worker knows how to do: job handlers and periodic jobs.

Packages register here with decorators, at import time (see
``beacon/plugins.py``):

    @handler("send_digest")
    async def send_digest(db, payload): ...

    @periodic("lease_sweep", every=60, timeout=30)
    async def lease_sweep(db, payload): ...

``timeout`` is how many seconds one attempt of that kind may run. It is
optional, and a job enqueued with its own ``timeout_seconds`` overrides it.

``when`` makes a periodic job conditional on the settings: the KB poller is
scheduled only when a KB is configured, so a deployment without one has no
``kb.*`` job rows at all.

A handler gets a database session and the job's JSON payload. It must not
commit: the worker commits the handler's writes together with marking the
job finished, so a job either happened completely or will be retried.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.models import Job
from beacon.registry import Registry
from beacon.worker.jobs import check_timeout, enqueue

Handler = Callable[[AsyncSession, dict[str, Any]], Awaitable[None]]


def _always(settings: Settings) -> bool:
    return True


@dataclass(frozen=True)
class Periodic:
    name: str
    every_seconds: float
    # Scheduled only while this returns True for the worker's settings.
    when: Callable[[Settings], bool] = _always


handlers: Registry[str, Handler] = Registry("job kind")
schedule: Registry[str, Periodic] = Registry("periodic job")
# Only the kinds that set their own timeout.
timeouts: dict[str, float] = {}


def handler(kind: str, *, timeout: float | None = None) -> Callable[[Handler], Handler]:
    def decorator(fn: Handler) -> Handler:
        checked = check_timeout(timeout) if timeout is not None else None
        handlers.add(kind, fn)
        if checked is not None:
            timeouts[kind] = checked
        return fn

    return decorator


def periodic(
    name: str,
    every: float,
    *,
    timeout: float | None = None,
    when: Callable[[Settings], bool] = _always,
) -> Callable[[Handler], Handler]:
    """A handler that the worker also enqueues every ``every`` seconds
    (while ``when(settings)`` is true)."""

    def decorator(fn: Handler) -> Handler:
        handler(name, timeout=timeout)(fn)
        schedule.add(name, Periodic(name=name, every_seconds=every, when=when))
        return fn

    return decorator


def periodic_key(name: str, slot: int) -> str:
    """The dedupe key of periodic job ``name``'s run for time slot ``slot``
    (``now // every``): unique in the table, so a slot runs once."""
    return f"periodic:{name}:{slot}"


async def run_now(db: AsyncSession, name: str, *, now: datetime) -> bool:
    """Queue a run of periodic job ``name`` for ``now`` (the caller commits),
    unless one is already waiting or running: then nothing is added and a
    burst of requests is one run. True when this call queued the run.

    The run has a key of its own, never a periodic slot's, so the worker
    still enqueues every slot, and a request made after the last run has
    finished queues a new one. Two requests at once are serialised by an
    advisory lock held until the caller commits."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"run_now:{name}"))))
    waiting = await db.scalar(
        select(Job.id)
        .where(Job.kind == name, Job.finished_at.is_(None), Job.failed_at.is_(None))
        .limit(1)
    )
    if waiting is not None:
        return False
    key = f"{name}.now:{int(now.timestamp() * 1000)}"
    return await enqueue(db, name, run_after=now, dedupe_key=key) is not None
