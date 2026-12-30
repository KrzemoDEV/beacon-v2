"""What the worker knows how to do: job handlers and periodic jobs.

Packages register here with decorators, at import time (see
``beacon/plugins.py``):

    @handler("send_digest")
    async def send_digest(ctx: JobContext) -> None: ...

    @periodic("lease_sweep", every=lambda s: s.lease_sweep_interval_seconds, timeout=30)
    async def lease_sweep(ctx: JobContext) -> None: ...

``every`` is a number of seconds, or a function of the worker's settings when
the interval is configurable: it is read when the worker schedules, never at
import, so importing a job module does not parse the environment.

``timeout`` is how many seconds one attempt of that kind may run. It is
optional, and a job enqueued with its own ``timeout_seconds`` overrides it.

``requested=True`` marks a kind that somebody is waiting for (a click in the
panel, mostly a model call). The worker runs those in a lane of their own, so
a slow background job never holds them up, nor they it.

``when`` makes a periodic job conditional on the settings: the KB poller is
scheduled only when a KB is configured, so a deployment without one has no
``kb.*`` job rows at all.

A handler gets a ``JobContext``: the database session, the job's JSON
payload, the worker's settings and the moment the job runs for. It must not
commit: the worker commits the handler's writes together with marking the
job finished, so a job either happened completely or will be retried.
"""

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.clock import utcnow
from beacon.config import Settings
from beacon.models import Job
from beacon.registry import Registry
from beacon.worker.jobs import check_timeout, enqueue


@dataclass(frozen=True, slots=True)
class JobContext:
    """Everything a handler may use; the worker builds one per attempt."""

    db: AsyncSession
    payload: dict[str, Any]
    settings: Settings
    # The moment the job runs for: the payload's ``now`` when it has one
    # (``beacon-worker run-once ... --now``), else the clock (``payload_now``).
    now: datetime


Handler = Callable[[JobContext], Awaitable[None]]
# A periodic job's interval in seconds, read from the worker's settings.
Interval = Callable[[Settings], float]


def payload_now(payload: dict[str, Any]) -> datetime:
    """``now`` from a job payload (an ISO date or datetime), else the clock."""
    value = payload.get("now")
    if not value:
        return utcnow()
    parsed = datetime.fromisoformat(str(value))
    if len(str(value)) <= 10:  # a bare date: noon, so "today" is unambiguous
        parsed = datetime.combine(parsed.date(), time(12))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def job_context(db: AsyncSession, payload: dict[str, Any], settings: Settings) -> JobContext:
    """The context of one attempt of a job with ``payload``."""
    return JobContext(db=db, payload=payload, settings=settings, now=payload_now(payload))


def _always(settings: Settings) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class Periodic:
    name: str
    every: Interval
    # Scheduled only while this returns True for the worker's settings.
    when: Callable[[Settings], bool] = _always


handlers: Registry[str, Handler] = Registry("job kind")
schedule: Registry[str, Periodic] = Registry("periodic job")
# Only the kinds that set their own timeout.
timeouts: dict[str, float] = {}
# The kinds that run in the worker's "requested" lane.
requested_kinds: set[str] = set()


def handler(
    kind: str, *, timeout: float | None = None, requested: bool = False
) -> Callable[[Handler], Handler]:
    def decorator(fn: Handler) -> Handler:
        checked = check_timeout(timeout) if timeout is not None else None
        handlers.add(kind, fn)
        if checked is not None:
            timeouts[kind] = checked
        if requested:
            requested_kinds.add(kind)
        return fn

    return decorator


def _fixed(seconds: float) -> Interval:
    def interval(settings: Settings) -> float:
        return seconds

    return interval


def periodic(
    name: str,
    every: float | Interval,
    *,
    timeout: float | None = None,
    when: Callable[[Settings], bool] = _always,
) -> Callable[[Handler], Handler]:
    """A handler that the worker also enqueues every ``every`` seconds (while
    ``when(settings)`` is true), unless its previous run is still open."""
    interval = every if callable(every) else _fixed(every)

    def decorator(fn: Handler) -> Handler:
        handler(name, timeout=timeout)(fn)
        schedule.add(name, Periodic(name=name, every=interval, when=when))
        return fn

    return decorator


def periodic_key(name: str, slot: int) -> str:
    """The dedupe key of periodic job ``name``'s run for time slot ``slot``
    (``now // every``): unique in the table, so a slot runs once."""
    return f"periodic:{name}:{slot}"


async def open_periodic(db: AsyncSession, names: Collection[str]) -> set[str]:
    """Which of these periodic jobs have a scheduled run that has not ended
    (waiting, running or backing off). Only the schedule's own runs count, by
    their key: a kind may also be queued on demand, with a payload."""
    found = await db.scalars(
        select(Job.kind)
        .where(
            Job.kind.in_(names),
            Job.dedupe_key.startswith("periodic:"),
            Job.finished_at.is_(None),
            Job.failed_at.is_(None),
        )
        .distinct()
    )
    return set(found)


async def run_now(db: AsyncSession, name: str, *, now: datetime) -> bool:
    """Queue a run of periodic job ``name`` for ``now`` (the caller commits),
    unless one is already waiting or running: then nothing is added and a
    burst of requests is one run. True when this call queued the run.

    The run has a key of its own, never a periodic slot's, so it takes no
    slot's place, and a request made after the last run has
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
