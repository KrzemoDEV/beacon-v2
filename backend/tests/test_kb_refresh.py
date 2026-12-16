"""``POST /projects/{slug}/kb/refresh``: re-read the KB now instead of at the
next minute, without stacking polls however often it is clicked."""

import asyncio
import math
import time
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import plugins
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.models import Job
from beacon.worker.main import Worker
from tests.board_helpers import fetch, run_db
from tests.kb_helpers import seeded_kb, use_kb
from tests.test_enroll_concurrency import run

# The built-in job kinds (kb.poll among them) register on import.
plugins.load()

URL = "/api/projects/demo/kb/refresh"


async def _polls(db: AsyncSession) -> list[Job]:
    return list(await db.scalars(select(Job).where(Job.kind == "kb.poll")))


def polls(settings: Settings) -> list[Job]:
    return run_db(settings, _polls)


@pytest.fixture
def kb_client(user_client: TestClient) -> TestClient:
    use_kb(user_client, seeded_kb().kb(writable=False))
    assert (
        user_client.post("/api/projects", json={"slug": "demo", "name": "Demo"}).status_code == 201
    )
    patched = user_client.patch("/api/projects/demo", json={"kb_path": "projects/demo"})
    assert patched.status_code == 200, patched.text
    return user_client


def test_a_refresh_queues_one_poll_due_now(kb_client: TestClient, settings: Settings) -> None:
    response = kb_client.post(URL)

    assert response.status_code == 202, response.text
    assert response.json()["queued"] is True
    [job] = polls(settings)
    assert job.run_after <= job.created_at
    audit = fetch(settings, "SELECT action, actor_kind FROM audit WHERE action = 'kb.refresh'")
    assert [tuple(row) for row in audit] == [("kb.refresh", "human")]


def test_repeated_clicks_do_not_stack_polls(kb_client: TestClient, settings: Settings) -> None:
    first = kb_client.post(URL)
    again = kb_client.post(URL)

    assert (first.status_code, again.status_code) == (202, 202)
    assert (first.json()["queued"], again.json()["queued"]) == (True, False)
    assert len(polls(settings)) == 1


def _worker_do(settings: Settings, action: str) -> None:
    """Run one worker step against the test database: ``schedule`` the due
    periodic slots at the next minute boundary, or ``run`` one job."""
    kb_on = settings.model_copy(update={"kb_url": "http://127.0.0.1:9"})

    async def step() -> None:
        engine = create_engine(settings.database_url)
        try:
            worker = Worker(create_session_factory(engine), kb_on)
            if action == "run":
                await worker.run_once()
            else:
                every = 60
                await worker.schedule_due(now=(math.floor(time.time() / every) + 1) * every)
        finally:
            await engine.dispose()

    asyncio.run(step())


def test_a_refresh_after_the_poll_ran_queues_another(
    kb_client: TestClient, settings: Settings
) -> None:
    """The first click's poll ran and finished: a second click in the same
    minute asks for a new read instead of being told one is already queued."""
    assert kb_client.post(URL).json()["queued"] is True
    _worker_do(settings, "run")
    [first] = polls(settings)
    assert first.finished_at is not None

    again = kb_client.post(URL)

    assert again.json()["queued"] is True
    assert len(polls(settings)) == 2


def test_a_refresh_leaves_the_scheduled_slot_alone(
    kb_client: TestClient, settings: Settings
) -> None:
    """A refresh does not take the next minute's slot key: the worker still
    adds its regular poll, and the refresh does not consume it."""
    kb_client.post(URL)
    _worker_do(settings, "run")
    kb_client.post(URL)

    _worker_do(settings, "schedule")

    keys = sorted(job.dedupe_key or "" for job in polls(settings))
    assert len(keys) == 3
    assert sum(key.startswith("periodic:kb.poll:") for key in keys) == 1


def test_two_refreshes_at_once_queue_one_poll(settings: Settings) -> None:
    async def scenario(client: httpx2.AsyncClient, app: Any) -> None:
        app.state.kb = seeded_kb().kb(writable=False)
        assert (await client.post("/api/projects", json={"slug": "demo", "name": "D"})).is_success
        linked = await client.patch("/api/projects/demo", json={"kb_path": "projects/demo"})
        assert linked.status_code == 200

        responses = await asyncio.gather(client.post(URL), client.post(URL))

        assert [r.status_code for r in responses] == [202, 202]
        assert sorted(r.json()["queued"] for r in responses) == [False, True]
        async with app.state.session_factory() as db:
            assert len(await _polls(db)) == 1

    run(settings, scenario)


def test_without_the_kb_link_a_refresh_is_refused(
    user_client: TestClient, settings: Settings
) -> None:
    user_client.post("/api/projects", json={"slug": "demo", "name": "Demo"})

    response = user_client.post(URL)

    assert (response.status_code, response.json()["code"]) == (409, "kb_off")
    assert polls(settings) == []


def test_without_a_kb_path_a_refresh_is_refused(
    user_client: TestClient, settings: Settings
) -> None:
    use_kb(user_client, seeded_kb().kb(writable=False))
    user_client.post("/api/projects", json={"slug": "demo", "name": "Demo"})

    response = user_client.post(URL)

    assert (response.status_code, response.json()["code"]) == (409, "kb_no_path")
    assert polls(settings) == []


def test_an_archived_project_is_not_polled_so_it_is_refused(
    kb_client: TestClient, settings: Settings
) -> None:
    kb_client.post("/api/projects/demo/archive")

    response = kb_client.post(URL)

    assert (response.status_code, response.json()["code"]) == (409, "project_archived")
    assert polls(settings) == []


def test_an_unknown_project_is_404(kb_client: TestClient) -> None:
    assert kb_client.post("/api/projects/nope/kb/refresh").status_code == 404


def test_a_refresh_needs_the_panel_login(client: TestClient, settings: Settings) -> None:
    assert client.post(URL).status_code == 401
    assert polls(settings) == []
