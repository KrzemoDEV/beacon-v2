"""Deleting a task (``DELETE /api/tasks/{id}``): what goes with it, what
refuses it, and a delete racing an assign."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import ORCHESTRATOR, OWNER
from beacon.board import deletion, service
from beacon.config import Settings
from beacon.errors import DomainError, Forbidden, NotFound
from beacon.reviews.jobs import STALE_AFTER
from beacon.reviews.submit import PENDING_STALE_AFTER
from tests.board_helpers import (
    add_session,
    assign,
    create,
    fetch,
    in_db,
    race_a_delete,
    run_db,
    task_row,
)
from tests.conftest import enroll_machine

# Every table that holds rows of one task only, keyed by its task_id.
OWNED_TABLES = (
    "assignments",
    "directives",
    "review_runs",
    "review_comments",
    "code_reviews",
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


def add_run(settings: Settings, task_id: str, *, status: str, ago: timedelta) -> None:
    at = datetime.now(UTC) - ago
    fetch(
        settings,
        "INSERT INTO review_runs (run_id, task_id, pr_number, commit_sha, model, status, "
        "created_at) VALUES (:r, :t, 1, :sha, 'm', :s, :at) RETURNING 1",
        r=f"run-{status}",
        t=task_id,
        sha="a" * 40,
        s=status,
        at=at,
    )


def add_draft(settings: Settings, task_id: str) -> None:
    now = datetime.now(UTC)
    fetch(
        settings,
        "INSERT INTO review_comments (comment_id, task_id, pr_number, commit_sha, path, line, "
        "side, body, author_kind, run_id, state, created_at, updated_at) VALUES "
        "('c1', :t, 1, :sha, 'a.py', 1, 'RIGHT', 'Why?', 'reviewer_model', 'run-done', 'draft', "
        ":now, :now) RETURNING 1",
        t=task_id,
        sha="a" * 40,
        now=now,
    )


def add_review(settings: Settings, task_id: str, *, state: str, ago: timedelta) -> None:
    fetch(
        settings,
        "INSERT INTO code_reviews (review_id, task_id, pr_number, commit_sha, event, state, "
        "actor_kind, actor_id, created_at) VALUES (:r, :t, 1, :sha, 'COMMENT', :s, 'human', "
        "'owner', :at) RETURNING 1",
        r=f"rev-{state}",
        t=task_id,
        sha="a" * 40,
        s=state,
        at=datetime.now(UTC) - ago,
    )


def add_embedding(settings: Settings, task_id: str) -> None:
    now = datetime.now(UTC)
    fetch(
        settings,
        "INSERT INTO embeddings (source_kind, source_id, chunk_no, content, content_sha256, "
        "source_at, created_at) VALUES ('task_result', :t, 0, 'the result', :sha, :now, :now) "
        "RETURNING 1",
        t=task_id,
        sha="e" * 64,
        now=now,
    )


def release(settings: Settings, task_id: str) -> None:
    async def go(db: AsyncSession) -> None:
        await service.release_task(db, OWNER, task_id, settings=settings)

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
    # An attempt with its grant and brief, then a finished review with a draft.
    assign(on, task_id)
    release(on, task_id)
    add_run(settings, task_id, status="done", ago=timedelta(hours=1))
    add_draft(settings, task_id)
    add_review(settings, task_id, state="submitted", ago=timedelta(hours=1))
    add_embedding(settings, task_id)
    before = owned_rows(settings, task_id)
    assert all(before[t] > 0 for t in ("assignments", "review_runs", "tool_grants", "embeddings"))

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


@pytest.mark.parametrize("status", ["queued", "running"])
def test_a_task_with_an_open_model_review_is_refused(
    user_client: TestClient, settings: Settings, status: str
) -> None:
    task_id = create(settings)
    add_run(settings, task_id, status=status, ago=timedelta(minutes=1))

    refused(user_client, task_id, "run_open")

    assert task_row(settings, task_id) is not None


def test_a_model_review_that_stopped_progressing_does_not_block_the_delete(
    user_client: TestClient, settings: Settings
) -> None:
    task_id = create(settings)
    add_run(settings, task_id, status="running", ago=STALE_AFTER + timedelta(minutes=1))

    assert delete(user_client, task_id).status_code == 204


def test_a_task_with_a_review_on_its_way_to_github_is_refused(
    user_client: TestClient, settings: Settings
) -> None:
    task_id = create(settings)
    add_review(settings, task_id, state="pending", ago=timedelta(seconds=5))

    refused(user_client, task_id, "submit_in_flight")


def test_a_review_submit_that_died_long_ago_does_not_block_the_delete(
    user_client: TestClient, settings: Settings
) -> None:
    task_id = create(settings)
    add_review(settings, task_id, state="pending", ago=PENDING_STALE_AFTER + timedelta(minutes=1))

    assert delete(user_client, task_id).status_code == 204


def test_a_task_another_depends_on_is_refused(user_client: TestClient, settings: Settings) -> None:
    first = create(settings)
    create(settings, title="second", depends_on=first)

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


async def _delete_and_assign(settings: Settings, task_id: str) -> dict[str, str]:
    """Run a delete and an assign of ``task_id`` at the same moment, each in
    its own session; how each ended ("ok" or the refusal's class)."""

    async def delete_it(db: AsyncSession) -> None:
        await deletion.delete_task(db, OWNER, task_id)

    async def assign_it(db: AsyncSession) -> None:
        await service.assign_task(db, OWNER, task_id, "s1", settings=settings)

    async def outcome(fn: Any) -> str:
        try:
            await in_db(settings, fn)
        except DomainError as exc:
            return type(exc).__name__
        return "ok"

    deleted, assigned = await asyncio.gather(outcome(delete_it), outcome(assign_it))
    return {"delete": deleted, "assign": assigned}


def test_a_delete_and_an_assign_at_once_never_leave_a_lease_on_a_deleted_task(
    settings: Settings,
) -> None:
    add_session(settings)
    for n in range(6):  # a race: try it a few times
        task_id = create(settings, title=f"race {n}")

        result = asyncio.run(_delete_and_assign(settings, task_id))

        task = task_row(settings, task_id)
        leases = fetch(settings, "SELECT task_id FROM assignments WHERE released_at IS NULL")
        if result == {"delete": "ok", "assign": "NotFound"}:
            assert task is None and leases == []
        else:
            # The assign took the lock first: the lease stands, the delete
            # was refused, and the session gives the task back for the next round.
            assert result == {"delete": "Conflict", "assign": "ok"}
            assert task is not None and [row.task_id for row in leases] == [task_id]
            release(settings, task_id)


def test_a_task_created_to_depend_on_a_task_being_deleted_is_a_404_not_a_500(
    settings: Settings,
) -> None:
    first = create(settings)
    spec = service.TaskSpec(title="second", brief="Builds on the first task.", depends_on=first)

    async def create_dependent(db: AsyncSession) -> None:
        await service.create_task(db, OWNER, spec)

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
        return await service.deliver_next_directive(db, "s1", "UserPromptSubmit", "ev-1")

    delivered = run_db(settings, next_hook)
    assert delivered is not None
    assert (delivered.kind, delivered.payload) == (
        "withdraw_task",
        {"task_id": task_id, "title": "Round totals", "reason": "deleted"},
    )
