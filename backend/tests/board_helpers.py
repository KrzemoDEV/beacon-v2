"""Shared helpers for the Board tests: run service code against the test
database, and create the sessions and projects tasks are assigned to."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER, Principal
from beacon.board import deletion, leases
from beacon.board import tasks as board_tasks
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.domain.status import SessionStatus
from beacon.models import AgentSession, Project, ProjectRepo


async def in_db[T](settings: Settings, fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run ``fn`` in its own database session and commit what it did."""
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            result = await fn(db)
            await db.commit()
            return result
    finally:
        await engine.dispose()


def run_db[T](settings: Settings, fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    return asyncio.run(in_db(settings, fn))


def now() -> datetime:
    return datetime.now(UTC)


def add_session(
    settings: Settings,
    session_id: str = "s1",
    *,
    machine: str = "mac-mini",
    tool: str = "claude-code",
    status: SessionStatus = SessionStatus.WORKING,
    project_id: str | None = None,
    seen_ago: timedelta = timedelta(0),
    cwd: str | None = None,
) -> None:
    async def go(db: AsyncSession) -> None:
        at = now() - seen_ago
        db.add(
            AgentSession(
                session_id=session_id,
                machine=machine,
                tool=tool,
                status=status,
                first_seen_at=at,
                last_event_at=at,
                last_event_received_at=at,
                news_at=at,
                project_id=project_id,
                cwd=cwd,
            )
        )

    run_db(settings, go)


def add_project(
    settings: Settings,
    project_id: str = "p1",
    slug: str = "demo",
    *,
    stale_after_seconds: int | None = None,
    repos: Sequence[str] = (),
) -> None:
    """A project, owning ``repos`` (normalised remotes, ``host/owner/name``)."""

    async def go(db: AsyncSession) -> None:
        db.add(
            Project(
                project_id=project_id,
                slug=slug,
                name=slug,
                created_at=now(),
                stale_after_seconds=stale_after_seconds,
            )
        )
        # flush: the project row first, the repos reference it.
        await db.flush()
        for remote in repos:
            db.add(ProjectRepo(remote_url_normalized=remote, project_id=project_id, added_at=now()))

    run_db(settings, go)


def create(settings: Settings, actor: Principal = OWNER, **spec: Any) -> str:
    """Create a task through the service; returns its id."""
    spec.setdefault("title", "Fix the flaky test")
    spec.setdefault("brief", "Find out why test_x fails one run in ten, and fix it.")

    async def go(db: AsyncSession) -> str:
        task = await board_tasks.create_task(db, actor, board_tasks.TaskSpec(**spec))
        return task.task_id

    return run_db(settings, go)


def assign(settings: Settings, task_id: str, session_id: str = "s1") -> None:
    async def go(db: AsyncSession) -> None:
        await leases.assign_task(db, OWNER, task_id, session_id, settings=settings)

    run_db(settings, go)


def fetch(settings: Settings, sql: str, **params: Any) -> list[Any]:
    async def go(db: AsyncSession) -> list[Any]:
        return list((await db.execute(text(sql), params)).all())

    return run_db(settings, go)


def task_row(settings: Settings, task_id: str) -> Any:
    from beacon.models import Task

    async def go(db: AsyncSession) -> Any:
        return await db.scalar(select(Task).where(Task.task_id == task_id))

    return run_db(settings, go)


async def until_a_write_waits(db: AsyncSession) -> None:
    """Return once another connection waits for a lock (``pg_stat_activity``),
    or fail after 10 s: the deadline, not a sleep, decides the ordering."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        # Postgres keeps one picture of the activity per transaction: ask for a new one.
        await db.execute(text("SELECT pg_stat_clear_snapshot()"))
        waiting = await db.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
        if waiting:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the second write never waited for the first one's lock")


def race_a_delete(
    settings: Settings, task_id: str, other: Callable[[AsyncSession], Awaitable[Any]]
) -> Exception | None:
    """Delete ``task_id`` and, while the delete holds the task's lock but has
    not committed, run ``other`` in its own session; the delete commits once
    ``other`` waits for a lock. Returns what ``other`` raised (None: it
    committed)."""

    async def delete_it(db: AsyncSession) -> None:
        await deletion.delete_task(db, OWNER, task_id)

    return race_behind(settings, delete_it, other)


def race_behind(
    settings: Settings,
    holder: Callable[[AsyncSession], Awaitable[Any]],
    waiter: Callable[[AsyncSession], Awaitable[Any]],
) -> Exception | None:
    """Run ``holder`` in a session and, while it holds its locks but has not
    committed, ``waiter`` in another; ``holder`` commits once ``waiter`` waits
    for a lock, so the order is fixed by the database, not by timing. Returns
    what ``waiter`` raised (None: it committed). ``holder`` must not raise."""

    async def go() -> Exception | None:
        engine = create_engine(settings.database_url)
        factory = create_session_factory(engine)

        async def run_waiter() -> None:
            async with factory() as db:
                await waiter(db)
                await db.commit()

        try:
            async with factory() as holding, factory() as watching:
                await holder(holding)
                pending = asyncio.ensure_future(run_waiter())
                await until_a_write_waits(watching)
                await holding.commit()
                try:
                    await pending
                except Exception as exc:
                    return exc
                return None
        finally:
            await engine.dispose()

    return asyncio.run(go())


def session_principal(session_id: str = "s1", machine: str = "mac-mini") -> Principal:
    return Principal(
        kind="session",
        id=session_id,
        machine_id="m1",
        machine_name=machine,
        session_id=session_id,
    )
