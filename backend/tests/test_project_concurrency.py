"""Creating projects and attaching repositories under real concurrency.

Every create path checks for a duplicate before it inserts. Two requests that
both pass the check before either inserts must still end in the same clean
refusal the sequential duplicate gets, never a 500 from the unique index. As
in ``test_enroll_concurrency``, an async client talks to the app in-process,
so each request has its own connection and transaction, and a barrier holds
both inside their transactions until both have checked.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.config import Settings
from beacon.models import AuditEntry, Project, ProjectRepo
from tests.kb_helpers import seeded_kb
from tests.test_enroll_concurrency import run

REMOTE = "github.com/example/demo"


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
