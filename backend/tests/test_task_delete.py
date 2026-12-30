"""Deleting a task (``DELETE /api/tasks/{id}``): what goes with it, what
refuses it, and a delete racing an assign."""

import asyncio
import hashlib
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import ORCHESTRATOR, OWNER
from beacon.board import deletion
from beacon.board import leases as board_leases
from beacon.board import tasks as board_tasks
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden, NotFound
from tests.board_helpers import (
    add_session,
    assign,
    create,
    fetch,
    in_db,
    race_a_delete,
    race_behind,
    run_db,
    session_principal,
    task_row,
)
from tests.conftest import enroll_machine, live_stream
from tests.review_helpers import PULL, add_pull

# Every table that holds rows of one task only, keyed by its task_id.
OWNED_TABLES = (
    "assignments",
    "directives",
    "task_specs",
)


def owned_rows(settings: Settings, task_id: str) -> dict[str, int]:
    counts = {
        table: fetch(settings, f"SELECT count(*) FROM {table} WHERE task_id = :t", t=task_id)[0][0]
        for table in OWNED_TABLES
    }
    counts["tool_grants"] = fetch(settings, "SELECT count(*) FROM tool_grants")[0][0]
    counts["embeddings"] = fetch(
        settings,
        "SELECT count(*) FROM embeddings WHERE source_kind = 'task_result' AND source_id = :t",
        t=task_id,
    )[0][0]
    return counts


def add_embedding(settings: Settings, task_id: str) -> None:
    now = datetime.now(UTC)
    fetch(
        settings,
        "INSERT INTO embeddings (source_kind, source_id, chunk_no, content, content_sha256, "
        "source_at, created_at) VALUES ('task_result', :t, 0, 'the result', :sha, :now, :now) "
        "RETURNING 1",
        t=task_id,
        sha=hashlib.sha256(task_id.encode()).hexdigest(),
        now=now,
    )


def release(settings: Settings, task_id: str) -> None:
    async def go(db: AsyncSession) -> None:
        await board_leases.release_task(db, OWNER, task_id, settings=settings)

    asyncio.run(in_db(settings, go))


def delete(client: TestClient, task_id: str) -> Any:
    return client.delete(f"/api/tasks/{task_id}")


def test_deleting_a_task_removes_it_and_everything_only_it_owned(
    user_client: TestClient, settings: Settings
) -> None:
    # Grants and briefs are only stored with permissions and directives on.
    on = settings.model_copy(update={"permissions_enabled": True, "directives_enabled": True})
    add_session(settings)
    task_id = create(settings, permitted_tools=["Bash"])
    other = create(settings, title="another task")
    # An attempt with its grant and brief.
    assign(on, task_id)
    release(on, task_id)
    add_embedding(settings, task_id)
    before = owned_rows(settings, task_id)
    assert all(before[t] > 0 for t in ("assignments", "tool_grants", "embeddings"))

    response = delete(user_client, task_id)

    assert response.status_code == 204, response.text
    assert user_client.get(f"/api/tasks/{task_id}").status_code == 404
    assert [t["task_id"] for t in user_client.get("/api/tasks").json()] == [other]
    assert owned_rows(settings, task_id) == {
        **{table: 0 for table in OWNED_TABLES},
        "tool_grants": 0,
        "embeddings": 0,
    }
    # The history keeps pointing at it: the audit log is append-only.
    (row,) = fetch(
        settings,
        "SELECT actor_kind, detail FROM audit WHERE action = 'task.delete' AND target = :t",
        t=task_id,
    )
    assert (row.actor_kind, row.detail) == ("human", "status=queued attempts=1")
    assert len(fetch(settings, "SELECT 1 FROM audit WHERE target = :t", t=task_id)) > 1


def test_the_pull_request_of_a_deleted_task_keeps_its_reviews(
    user_client: TestClient, settings: Settings
) -> None:
    task_id = create(settings)
    add_pull(settings)
    fetch(
        settings,
        "UPDATE tasks SET pull_id = :p WHERE task_id = :t RETURNING 1",
        p=PULL,
        t=task_id,
    )
    # A model review under way does not hold the task either: it is the pull request's.
    fetch(
        settings,
        "INSERT INTO review_runs (run_id, pull_id, commit_sha, model, status, created_at) "
        "VALUES ('r1', :p, 'abc', 'm', 'running', now()) RETURNING 1",
        p=PULL,
    )

    assert delete(user_client, task_id).status_code == 204

    (listed,) = user_client.get("/api/pulls").json()["pulls"]
    assert (listed["pull_id"], listed["task_id"]) == (PULL, None)
    runs = user_client.get(f"/api/pulls/{PULL}/review/activity").json()["runs"]
    assert [(run["run_id"], run["status"]) for run in runs] == [("r1", "running")]


def test_a_delete_leaves_the_embeddings_of_other_tasks(
    user_client: TestClient, settings: Settings
) -> None:
    gone = create(settings, title="gone")
    kept = create(settings, title="kept")
    add_embedding(settings, gone)
    add_embedding(settings, kept)

    assert delete(user_client, gone).status_code == 204

    remaining = fetch(
        settings, "SELECT source_id FROM embeddings WHERE source_kind = 'task_result'"
    )
    assert [row.source_id for row in remaining] == [kept]


def test_a_delete_tells_open_panels_with_a_task_frame(
    user_client: TestClient, settings: Settings
) -> None:
    expected = {"type": "task", "task_id": "", "status": "deleted"}
    with live_stream(user_client) as next_message:
        expected["task_id"] = create(settings)

        assert delete(user_client, expected["task_id"]).status_code == 204

        # The task's creation announced itself first; the delete's frame follows it.
        seen = [next_message()]
        while expected not in seen:
            seen.append(next_message())


def test_a_finished_task_can_be_deleted(user_client: TestClient, settings: Settings) -> None:
    task_id = create(settings)
    fetch(settings, "UPDATE tasks SET status = 'done' WHERE task_id = :t RETURNING 1", t=task_id)

    assert delete(user_client, task_id).status_code == 204
    assert task_row(settings, task_id) is None


# --- refusals ---------------------------------------------------------------------------


def refused(client: TestClient, task_id: str, code: str) -> None:
    response = delete(client, task_id)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == code


def test_a_task_a_session_holds_is_refused_until_released(
    user_client: TestClient, settings: Settings
) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)

    refused(user_client, task_id, "task_held")

    assert task_row(settings, task_id) is not None
    assert len(fetch(settings, "SELECT 1 FROM assignments WHERE released_at IS NULL")) == 1
    release(settings, task_id)
    assert delete(user_client, task_id).status_code == 204


def test_a_task_another_depends_on_is_refused(user_client: TestClient, settings: Settings) -> None:
    first = create(settings)
    create(settings, title="second", depends_on=[first])

    refused(user_client, first, "task_has_dependents")


def test_an_unknown_task_is_404(user_client: TestClient) -> None:
    assert delete(user_client, "nope").status_code == 404


def test_only_the_panel_login_deletes(user_client: TestClient, settings: Settings) -> None:
    client = user_client
    task_id = create(settings)
    token = enroll_machine(client)
    client.cookies.clear()

    anonymous = delete(client, task_id)
    machine = client.delete(f"/api/tasks/{task_id}", headers={"Authorization": f"Bearer {token}"})

    assert (anonymous.status_code, machine.status_code) == (401, 401)
    assert task_row(settings, task_id) is not None


def test_the_orchestrator_cannot_delete(settings: Settings) -> None:
    task_id = create(settings)

    async def go(db: AsyncSession) -> None:
        await deletion.delete_task(db, ORCHESTRATOR, task_id)

    with pytest.raises(Forbidden, match="only the operator"):
        asyncio.run(in_db(settings, go))
    assert task_row(settings, task_id) is not None


# --- a delete racing an assign ----------------------------------------------------------


async def _assign_it(db: AsyncSession, settings: Settings, task_id: str) -> None:
    await board_leases.assign_task(db, OWNER, task_id, "s1", settings=settings)


async def _claim_it(db: AsyncSession, settings: Settings, task_id: str) -> None:
    await board_leases.claim_task(
        db, session_principal("s1", "mac-mini"), task_id, settings=settings
    )


async def _delete_it(db: AsyncSession, task_id: str) -> None:
    await deletion.delete_task(db, OWNER, task_id)


# Each way a session takes a lease; both lock the task's row first. ``claim`` needs a task
# pinned to the session's machine and the board's briefs on.
TAKERS = [
    pytest.param(_assign_it, id="assign"),
    pytest.param(_claim_it, id="claim"),
]


def _taker_setup(settings: Settings) -> tuple[Settings, str]:
    on = settings.model_copy(update={"directives_enabled": True})
    add_session(settings)
    return on, create(settings, machine="mac-mini")


@pytest.mark.parametrize("take", TAKERS)
def test_a_lease_taken_while_the_task_is_being_deleted_finds_no_task(
    settings: Settings, take: Any
) -> None:
    on, task_id = _taker_setup(settings)

    raised = race_a_delete(on, task_id, lambda db: take(db, on, task_id))

    assert isinstance(raised, NotFound), raised
    assert task_row(settings, task_id) is None
    assert fetch(settings, "SELECT 1 FROM assignments") == []


@pytest.mark.parametrize("take", TAKERS)
def test_a_delete_issued_while_a_lease_is_being_taken_is_refused(
    settings: Settings, take: Any
) -> None:
    on, task_id = _taker_setup(settings)

    raised = race_behind(on, lambda db: take(db, on, task_id), lambda db: _delete_it(db, task_id))

    assert isinstance(raised, Conflict) and raised.code == "task_held", raised
    assert task_row(settings, task_id) is not None
    leases = fetch(settings, "SELECT task_id FROM assignments WHERE released_at IS NULL")
    assert [row.task_id for row in leases] == [task_id]


def test_a_task_created_to_depend_on_a_task_being_deleted_is_a_404_not_a_500(
    settings: Settings,
) -> None:
    first = create(settings)
    spec = board_tasks.TaskSpec(
        title="second", brief="Builds on the first task.", depends_on=[first]
    )

    async def create_dependent(db: AsyncSession) -> None:
        await board_tasks.create_task(db, OWNER, spec)

    raised = race_a_delete(settings, first, create_dependent)

    assert isinstance(raised, NotFound), raised
    assert fetch(settings, "SELECT count(*) FROM tasks")[0][0] == 0


# --- the session that held it ------------------------------------------------------------


def test_a_session_whose_task_was_released_then_deleted_still_learns_it_is_gone(
    user_client: TestClient, settings: Settings
) -> None:
    on = settings.model_copy(update={"directives_enabled": True})
    add_session(settings)
    task_id = create(settings, title="Round totals")
    assign(on, task_id)
    # The brief reached the session, so a release owes it a "withdrawn" notice.
    fetch(settings, "UPDATE assignments SET delivered_at = now() RETURNING 1")
    release(on, task_id)

    assert delete(user_client, task_id).status_code == 204

    async def next_hook(db: AsyncSession) -> Any:
        return await board_leases.deliver_next_directive(db, "s1", "UserPromptSubmit", "ev-1")

    delivered = run_db(settings, next_hook)
    assert delivered is not None
    assert (delivered.kind, delivered.payload) == (
        "withdraw_task",
        {"task_id": task_id, "title": "Round totals", "reason": "deleted"},
    )
