"""Creating, changing and deleting projects under real concurrency.

Every create path checks for a duplicate before it inserts. Two requests that
both pass the check before either inserts must still end in the same clean
refusal the sequential duplicate gets, never a 500 from the unique index. As
in ``test_enroll_concurrency``, an async client talks to the app in-process,
so each request has its own connection and transaction, and a barrier holds
both inside their transactions until both have checked.

A project delete (and a create) runs partition DDL, which takes table locks
on ``projects`` and ``ledger``. The tests at the end hold another request at
a fixed point, with its row lock or its read taken, and check that the two
end in answers, never in a deadlock's 500 or a stall of everyone else.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.api import events as events_api
from beacon.board import leases
from beacon.board import tasks as board_tasks
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.tasks import TaskStatus
from beacon.models import AgentSession, AuditEntry, Event, Project, ProjectRepo, Task
from tests import board_helpers
from tests.conftest import auth_for, make_event
from tests.kb_helpers import seeded_kb
from tests.ledger_helpers import body
from tests.test_enroll_concurrency import run

REMOTE = "github.com/example/demo"
REMOTE_URL = f"https://{REMOTE}.git"
OTHER_URL = "https://github.com/example/other.git"


def hold_writes_until_both_arrive(monkeypatch: pytest.MonkeyPatch, kind: type) -> None:
    """Make the first two sessions about to write a new or changed ``kind``
    row wait for each other, so both have done their duplicate check before
    either writes.

    The write is sent by an explicit ``flush``, by the autoflush before the
    next statement, or by the commit, so all three are held. Each session waits once; later inserts
    (a retry) are not held. The timeout turns a lost partner into a failure.
    """
    real_flush = AsyncSession.flush
    real_execute = AsyncSession.execute
    real_commit = AsyncSession.commit
    barrier = asyncio.Barrier(2)
    held: set[int] = set()

    async def hold(session: AsyncSession) -> None:
        if (
            len(held) < 2
            and id(session) not in held
            and any(isinstance(o, kind) for o in (*session.new, *session.dirty))
        ):
            held.add(id(session))
            async with asyncio.timeout(10):
                await barrier.wait()

    async def flush(self: AsyncSession, objects: Any = None) -> None:
        await hold(self)
        await real_flush(self, objects)

    async def execute(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        await hold(self)
        return await real_execute(self, *args, **kwargs)

    async def commit(self: AsyncSession) -> None:
        await hold(self)
        await real_commit(self)

    monkeypatch.setattr(AsyncSession, "flush", flush)
    monkeypatch.setattr(AsyncSession, "execute", execute)
    monkeypatch.setattr(AsyncSession, "commit", commit)


async def audit_targets(app: Any, action: str) -> list[str | None]:
    async with app.state.session_factory() as db:
        return list(await db.scalars(select(AuditEntry.target).where(AuditEntry.action == action)))


async def create(client: httpx2.AsyncClient, slug: str, **extra: Any) -> httpx2.Response:
    return await client.post("/api/projects", json={"slug": slug, "name": slug.title(), **extra})


def enter_together(monkeypatch: pytest.MonkeyPatch, *services: str) -> None:
    """Make the first two calls of the named ``projects`` service functions
    enter at the same moment, each inside its own open transaction (the
    route has already checked the KB path by then). Later calls are not held."""
    barrier = asyncio.Barrier(2)
    entered: list[None] = []

    def held(real: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        async def service(*args: Any, **kwargs: Any) -> Any:
            if len(entered) < 2:
                entered.append(None)
                async with asyncio.timeout(10):
                    await barrier.wait()
            return await real(*args, **kwargs)

        return service

    for name in services:
        monkeypatch.setattr(projects, name, held(getattr(projects, name)))


def test_two_creates_of_one_slug_end_in_one_project_and_a_clean_409(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    enter_together(monkeypatch, "create_project")

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        responses = await asyncio.gather(create(client, "demo"), create(client, "demo"))

        assert sorted(r.status_code for r in responses) == [201, 409]
        winner = next(r for r in responses if r.status_code == 201).json()
        loser = next(r for r in responses if r.status_code == 409).json()
        # The same refusal as a duplicate sent after the first one committed.
        sequential = await create(client, "demo")
        assert sequential.status_code == 409
        assert loser == sequential.json()

        async with app.state.session_factory() as db:
            ids = list(await db.scalars(select(Project.project_id)))
        assert ids == [winner["project_id"]]
        assert await audit_targets(app, "project.create") == [winner["project_id"]]

    run(settings, scenario)


def test_two_creates_of_different_projects_at_once_both_succeed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each create adds ledger partitions, DDL that locks the projects table."""
    enter_together(monkeypatch, "create_project")

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        responses = await asyncio.gather(create(client, "a"), create(client, "b"))

        assert [r.status_code for r in responses] == [201, 201]
        async with app.state.session_factory() as db:
            slugs = sorted(await db.scalars(select(Project.slug)))
        assert slugs == ["a", "b"]

    run(settings, scenario)


async def delete(client: httpx2.AsyncClient, slug: str) -> httpx2.Response:
    return await client.delete(f"/api/projects/{slug}", params={"confirm": slug})


def test_a_create_and_a_delete_at_once_both_succeed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both run ledger partition DDL that locks the projects table."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        assert (await create(client, "old")).status_code == 201
        enter_together(monkeypatch, "create_project", "delete_project")

        created, deleted = await asyncio.gather(create(client, "new"), delete(client, "old"))

        assert (created.status_code, deleted.status_code) == (201, 204)
        async with app.state.session_factory() as db:
            slugs = list(await db.scalars(select(Project.slug)))
        assert slugs == ["new"]

    run(settings, scenario)


def test_two_deletes_of_one_project_at_once_delete_it_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        project_id = (await create(client, "old")).json()["project_id"]
        enter_together(monkeypatch, "delete_project")

        responses = await asyncio.gather(delete(client, "old"), delete(client, "old"))

        # The second finds the project gone, as it would one moment later.
        assert sorted(r.status_code for r in responses) == [204, 404]
        assert (await delete(client, "old")).status_code == 404
        async with app.state.session_factory() as db:
            assert list(await db.scalars(select(Project.slug))) == []
        assert await audit_targets(app, "project.delete") == [project_id]

    run(settings, scenario)


def test_two_creates_with_one_kb_path_link_it_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    enter_together(monkeypatch, "create_project")

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        responses = await asyncio.gather(
            create(client, "demo", kb_path="projects/demo"),
            create(client, "other", kb_path="projects/demo"),
        )

        # The sequential case is a 422 from the KB path check; so is this one.
        assert sorted(r.status_code for r in responses) == [201, 422]
        winner = next(r for r in responses if r.status_code == 201).json()
        assert winner["kb_path"] == "projects/demo"
        async with app.state.session_factory() as db:
            slugs = list(await db.scalars(select(Project.slug)))
        assert slugs == [winner["slug"]]

    run(settings, scenario)


def test_two_projects_linking_one_kb_path_at_once_link_it_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        for slug in ("a", "b"):
            assert (await create(client, slug)).status_code == 201
        enter_together(monkeypatch, "update_project")

        responses = await asyncio.gather(
            *(
                client.patch(f"/api/projects/{slug}", json={"kb_path": "projects/demo"})
                for slug in ("a", "b")
            )
        )

        assert sorted(r.status_code for r in responses) == [200, 422]
        winner = next(r for r in responses if r.status_code == 200).json()
        async with app.state.session_factory() as db:
            linked = list(
                await db.scalars(select(Project.slug).where(Project.kb_path.is_not(None)))
            )
        assert linked == [winner["slug"]]

    run(settings, scenario)


def test_two_projects_attaching_one_repo_leave_it_with_one_and_a_repo_taken(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        for slug in ("a", "b"):
            assert (await create(client, slug)).status_code == 201
        hold_writes_until_both_arrive(monkeypatch, ProjectRepo)

        responses = await asyncio.gather(
            *(
                client.post(f"/api/projects/{slug}/repos", json={"remote_url": REMOTE})
                for slug in ("a", "b")
            )
        )

        assert sorted(r.status_code for r in responses) == [200, 409]
        loser = next(r for r in responses if r.status_code == 409)
        assert loser.json()["code"] == "repo_taken"
        winner = next(r for r in responses if r.status_code == 200).json()
        async with app.state.session_factory() as db:
            owners = list(await db.scalars(select(ProjectRepo.project_id)))
        assert owners == [winner["project_id"]]
        assert await audit_targets(app, "project.repo_add") == [winner["project_id"]]

    run(settings, scenario)


def test_one_project_attaching_one_repo_twice_at_once_adds_it_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        project_id = (await create(client, "a")).json()["project_id"]
        hold_writes_until_both_arrive(monkeypatch, ProjectRepo)

        responses = await asyncio.gather(
            *(client.post("/api/projects/a/repos", json={"remote_url": REMOTE}) for _ in range(2))
        )

        # Adding a repo the project already has is a no-op, at once or not.
        assert [r.status_code for r in responses] == [200, 200]
        assert all(r.json()["repos"] == [REMOTE] for r in responses)
        assert await audit_targets(app, "project.repo_add") == [project_id]

    run(settings, scenario)


def test_two_creates_with_nested_kb_paths_link_one_of_them(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Different paths, so the unique index lets both in; one space inside
    the other is still refused, as it is one request later."""
    enter_together(monkeypatch, "create_project")

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        requests = {"outer": "projects/demo", "inner": "projects/demo/20-Research"}
        responses = await asyncio.gather(
            *(create(client, slug, kb_path=path) for slug, path in requests.items())
        )

        assert sorted(r.status_code for r in responses) == [201, 422]
        winner = next(r for r in responses if r.status_code == 201).json()
        loser = next(r for r in responses if r.status_code == 422).json()
        # The same refusal as the losing request sent after the winner committed.
        (late,) = (slug for slug in requests if slug != winner["slug"])
        sequential = await create(client, late, kb_path=requests[late])
        assert loser == sequential.json()
        async with app.state.session_factory() as db:
            linked = list(await db.scalars(select(Project.slug)))
        assert linked == [winner["slug"]]

    run(settings, scenario)


def test_two_projects_linking_nested_kb_paths_at_once_link_one_of_them(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        for slug in ("a", "b"):
            assert (await create(client, slug)).status_code == 201
        enter_together(monkeypatch, "update_project")

        responses = await asyncio.gather(
            client.patch("/api/projects/a", json={"kb_path": "projects/demo"}),
            client.patch("/api/projects/b", json={"kb_path": "projects/demo/20-Research"}),
        )

        assert sorted(r.status_code for r in responses) == [200, 422]
        winner = next(r for r in responses if r.status_code == 200).json()
        async with app.state.session_factory() as db:
            linked = list(
                await db.scalars(select(Project.slug).where(Project.kb_path.is_not(None)))
            )
        assert linked == [winner["slug"]]

    run(settings, scenario)


def test_a_create_and_an_update_with_nested_kb_paths_link_one_of_them(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mix the lock order in ``_claim_kb_path`` is written for: a create
    (which also runs partition DDL) against a KB path change."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        assert (await create(client, "a")).status_code == 201
        enter_together(monkeypatch, "create_project", "update_project")

        created, updated = await asyncio.gather(
            create(client, "b", kb_path="projects/demo/20-Research"),
            client.patch("/api/projects/a", json={"kb_path": "projects/demo"}),
        )

        # Either may win; the other gets the refusal it would get a moment later.
        assert sorted([created.status_code, updated.status_code]) in ([200, 422], [201, 422])
        winner = "b" if created.status_code == 201 else "a"
        async with app.state.session_factory() as db:
            linked = list(
                await db.scalars(select(Project.slug).where(Project.kb_path.is_not(None)))
            )
        assert linked == [winner]

    run(settings, scenario)


# --- delete and create against other writers ----------------------------------

# Connections of this test database that wait for a lock right now.
LOCK_WAITS = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
)


class Gate:
    """Holds the first call of a function until ``release()``; ``arrived()``
    returns once that call is waiting (inside its request's transaction)."""

    def __init__(self) -> None:
        self._reached = asyncio.Event()
        self._released = asyncio.Event()

    async def hold(self) -> None:
        if self._reached.is_set():
            return  # only the first call
        self._reached.set()
        async with asyncio.timeout(10):
            await self._released.wait()

    async def arrived(self) -> None:
        async with asyncio.timeout(10):
            await self._reached.wait()

    def release(self) -> None:
        self._released.set()


def hold_first_call(monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> Gate:
    gate = Gate()
    real = getattr(module, name)

    async def held(*args: Any, **kwargs: Any) -> Any:
        await gate.hold()
        return await real(*args, **kwargs)

    monkeypatch.setattr(module, name, held)
    return gate


async def until_finished_or_waiting(app: Any, request: "asyncio.Task[Any]") -> None:
    """Return once ``request`` has finished or some connection waits for a
    lock. A deadline, not a sleep, decides the order."""
    deadline = time.monotonic() + 10
    async with app.state.session_factory() as db:
        while not request.done():
            waiting = await db.scalar(text(LOCK_WAITS))
            # A new transaction each round: pg_stat_activity is read once per transaction.
            await db.rollback()
            if waiting:
                return
            assert time.monotonic() < deadline, "the request neither finished nor waited"
            await asyncio.sleep(0.02)


@asynccontextmanager
async def a_long_read_of(app: Any, table: str) -> AsyncIterator[None]:
    """Another connection that has read ``table`` and keeps its transaction
    open (a slow job, say): it holds the lightest lock there is on it."""
    async with app.state.session_factory() as reader:
        await reader.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))
        yield
        await reader.rollback()


async def post_event(client: httpx2.AsyncClient, remote: str, session_id: str) -> httpx2.Response:
    event = make_event(git_remote=remote, session_id=session_id)
    return await client.post("/events", json=event, headers=auth_for(event))


async def project_with_a_session(client: httpx2.AsyncClient, slug: str, remote: str) -> str:
    """A project owning ``remote``, and a session of it that has reported."""
    project_id: str = (await create(client, slug)).json()["project_id"]
    added = await client.post(f"/api/projects/{slug}/repos", json={"remote_url": remote})
    assert added.status_code == 200, added.text
    assert (await post_event(client, remote, f"session-{slug}")).status_code == 204
    return project_id


async def project_of(app: Any, session_id: str) -> str | None:
    async with app.state.session_factory() as db:
        project_id = await db.scalar(
            select(AgentSession.project_id).where(AgentSession.session_id == session_id)
        )
    return project_id


def test_a_delete_waits_for_an_event_that_holds_its_session(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The event has written its session row and is about to read
    ``projects``. The delete takes that row before its table locks, so it
    waits for the event instead of the two waiting for each other."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await project_with_a_session(client, "demo", REMOTE_URL)
        gate = hold_first_call(monkeypatch, events_api, "announce")
        ingest = asyncio.create_task(post_event(client, REMOTE_URL, "session-demo"))
        await gate.arrived()
        deleting = asyncio.create_task(delete(client, "demo"))
        await until_finished_or_waiting(app, deleting)
        gate.release()

        ingested, deleted = await ingest, await deleting

        assert (ingested.status_code, deleted.status_code) == (204, 204), deleted.text
        assert await project_of(app, "session-demo") is None

    run(settings, scenario)


def test_an_event_waits_for_a_delete_that_holds_its_session(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other order: the delete has unlinked the session (row locked)
    and not committed yet when the session's next event arrives."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await project_with_a_session(client, "demo", REMOTE_URL)
        gate = hold_first_call(monkeypatch, projects, "announce_sessions")
        deleting = asyncio.create_task(delete(client, "demo"))
        await gate.arrived()
        ingest = asyncio.create_task(post_event(client, REMOTE_URL, "session-demo"))
        await until_finished_or_waiting(app, ingest)
        gate.release()

        deleted, ingested = await deleting, await ingest

        assert (deleted.status_code, ingested.status_code) == (204, 204), ingested.text
        # Stored, for a session that now belongs to no project.
        assert await project_of(app, "session-demo") is None
        async with app.state.session_factory() as db:
            events = list(await db.scalars(select(Event.session_id)))
        assert events == ["session-demo", "session-demo"]

    run(settings, scenario)


def test_a_delete_during_an_assign_is_refused_for_the_open_task(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The assign holds the task row and is about to check the task's
    dependency and attempts. The delete waits for the row, then finds the
    task assigned: still open."""

    async def setup(client: httpx2.AsyncClient, app: Any) -> None:
        assert (await create(client, "demo")).status_code == 201

    run(settings, setup)
    [(project_id,)] = board_helpers.fetch(settings, "SELECT project_id FROM projects")
    board_helpers.add_session(settings, "s1", project_id=project_id)
    task_id = board_helpers.create(settings, project_id=project_id)

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        gate = hold_first_call(monkeypatch, leases, "_check_task_ready")
        assigning = asyncio.create_task(
            client.post(f"/api/tasks/{task_id}/assign", json={"session_id": "s1"})
        )
        await gate.arrived()
        deleting = asyncio.create_task(delete(client, "demo"))
        await until_finished_or_waiting(app, deleting)
        gate.release()

        assigned, deleted = await assigning, await deleting

        assert assigned.status_code == 200, assigned.text
        assert deleted.status_code == 409, deleted.text
        assert deleted.json()["code"] == "project_has_open_tasks"
        async with app.state.session_factory() as db:
            task = await db.get_one(Task, task_id)
        assert (task.project_id, task.status) == (project_id, TaskStatus.ASSIGNED)

    run(settings, scenario)


def test_a_create_with_a_kb_path_and_a_delete_at_once_both_succeed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The create has checked its KB path and waits to enter the service
    while a delete runs: the check must not leave it holding a read of
    ``projects``, which the delete's DDL would wait for."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        assert (await create(client, "old")).status_code == 201
        gate = hold_first_call(monkeypatch, projects, "create_project")
        creating = asyncio.create_task(create(client, "new", kb_path="projects/demo"))
        await gate.arrived()
        deleting = asyncio.create_task(delete(client, "old"))
        await until_finished_or_waiting(app, deleting)
        gate.release()

        created, deleted = await creating, await deleting

        assert (created.status_code, deleted.status_code) == (201, 204), created.text
        assert created.json()["kb_path"] == "projects/demo"

    run(settings, scenario)


def test_a_delete_behind_a_long_read_answers_busy_and_events_go_on(
    settings: Settings,
) -> None:
    """While the delete waits for its table locks, no other request may
    queue behind it: hooks from every machine read ``projects``."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await project_with_a_session(client, "demo", REMOTE_URL)
        await project_with_a_session(client, "other", OTHER_URL)
        async with a_long_read_of(app, "projects"):
            started = time.monotonic()
            deleting = asyncio.create_task(delete(client, "demo"))
            await until_finished_or_waiting(app, deleting)

            sent = time.monotonic()
            async with asyncio.timeout(5):
                ingested = await post_event(client, OTHER_URL, "session-other")
            assert ingested.status_code == 204
            assert time.monotonic() - sent < 1

            async with asyncio.timeout(10):
                deleted = await deleting
            assert time.monotonic() - started < projects.LOCK_WAIT_SECONDS + 2

        assert deleted.status_code == 409, deleted.text
        assert deleted.json()["code"] == "project_busy"
        # Nothing of it happened: the project and its session's link are there.
        assert (await client.get("/api/projects/demo")).status_code == 200
        assert await project_of(app, "session-demo") is not None

    run(settings, scenario)


def test_a_create_behind_a_long_ledger_read_answers_busy(settings: Settings) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        async with a_long_read_of(app, "ledger"), asyncio.timeout(10):
            created = await create(client, "new")

        assert created.status_code == 409, created.text
        assert created.json()["code"] == "project_busy"
        assert (await client.get("/api/projects/new")).status_code == 404

    run(settings, scenario)


def test_a_create_behind_a_short_ledger_read_waits_for_it(settings: Settings) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        async with app.state.session_factory() as reader:
            await reader.execute(text("SELECT 1 FROM ledger LIMIT 1"))
            creating = asyncio.create_task(create(client, "new", repos=[REMOTE_URL]))
            await until_finished_or_waiting(app, creating)
            await reader.rollback()

        created = await creating

        assert created.status_code == 201, created.text
        assert created.json()["repos"] == [REMOTE]

    run(settings, scenario)


# --- an old project's first append, and a task filed as its project goes ------


async def append_to(client: httpx2.AsyncClient, slug: str) -> httpx2.Response:
    return await client.post(f"/api/projects/{slug}/ledger/entries", json=body())


async def a_project_without_partitions(settings: Settings) -> None:
    """Project ``old`` as one from before the ledger: written straight to
    the table after the app started (start-up gives every project its
    partitions), so it has none."""

    async def go(db: AsyncSession) -> None:
        db.add(Project(project_id="p-old", slug="old", name="Old", created_at=utcnow()))

    await board_helpers.in_db(settings, go)


def test_a_first_append_behind_a_long_ledger_read_answers_busy_and_hooks_go_on(
    settings: Settings,
) -> None:
    """A project from before the ledger gets its partitions at its first
    append: the same DDL as a create, so the same bounded wait. A session
    starting meanwhile reads the ledger for its digest and must not queue."""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await a_project_without_partitions(settings)
        await project_with_a_session(client, "other", OTHER_URL)
        # Something in its ledger, so the digest at SessionStart has an answer.
        assert (await append_to(client, "other")).status_code == 201
        async with a_long_read_of(app, "ledger"):
            appending = asyncio.create_task(append_to(client, "old"))
            await until_finished_or_waiting(app, appending)

            event = make_event(
                git_remote=OTHER_URL, session_id="session-other", hook_event_name="SessionStart"
            )
            sent = time.monotonic()
            async with asyncio.timeout(5):
                started = await client.post(
                    "/events",
                    json=event,
                    headers={**auth_for(event), "X-Beacon-Hook-Output": "context"},
                )
            assert started.status_code == 200, started.text
            assert time.monotonic() - sent < 1

            async with asyncio.timeout(10):
                appended = await appending

        assert appended.status_code == 409, appended.text
        assert appended.json()["code"] == "project_busy"
        # Asked again once the read is over, it goes through.
        assert (await append_to(client, "old")).status_code == 201

    run(settings.model_copy(update={"ledger_digest_enabled": True}), scenario)


def test_a_first_append_behind_a_short_ledger_read_waits_for_it(settings: Settings) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await a_project_without_partitions(settings)
        async with app.state.session_factory() as reader:
            await reader.execute(text("SELECT 1 FROM ledger LIMIT 1"))
            appending = asyncio.create_task(append_to(client, "old"))
            await until_finished_or_waiting(app, appending)
            await reader.rollback()

        assert (await appending).status_code == 201

    run(settings, scenario)


def test_a_task_filed_as_its_project_is_deleted_gets_the_project_refusal(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The task's request has checked the project and not yet written the
    task when the delete commits: a 404 for the project, as one moment
    later, not a 500 from the foreign key. (With partitions, the delete's
    DDL waits for the task request's read of ``projects`` instead.)"""

    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        await a_project_without_partitions(settings)
        real = board_tasks.check_project
        gate = Gate()

        async def checked_then_held(db: AsyncSession, project_id: str | None) -> None:
            await real(db, project_id)
            await gate.hold()

        monkeypatch.setattr(board_tasks, "check_project", checked_then_held)
        filing = asyncio.create_task(
            client.post(
                "/api/tasks", json={"title": "Fix it", "brief": "Fix it.", "project_id": "p-old"}
            )
        )
        await gate.arrived()
        assert (await delete(client, "old")).status_code == 204
        gate.release()

        filed = await filing

        assert filed.status_code == 404, filed.text
        async with app.state.session_factory() as db:
            assert list(await db.scalars(select(Task.task_id))) == []

    run(settings, scenario)
