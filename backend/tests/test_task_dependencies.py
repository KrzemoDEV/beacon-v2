"""The order of tasks: what a task waits for (several tasks), and the tasks
linked to it that its page lists (GET /api/tasks/{id}/related)."""

import asyncio
import dataclasses
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER
from beacon.board import deletion, dependencies, leases
from beacon.board import tasks as board_tasks
from beacon.config import Settings
from beacon.domain.task_order import order_of_work, through
from beacon.domain.tasks import TaskStatus
from beacon.errors import Conflict, Invalid, NotFound
from tests.board_helpers import (
    add_project,
    add_session,
    assign,
    create,
    fetch,
    in_db,
    race_behind,
    run_db,
    session_principal,
    until_a_write_waits,
)
from tests.conftest import enroll_machine, run_migrations


def _patch(settings: Settings, task_id: str, **fields: Any) -> None:
    async def go(db: AsyncSession) -> None:
        await board_tasks.update_task(db, OWNER, task_id, board_tasks.TaskPatch(**fields))

    run_db(settings, go)


def _finish(settings: Settings, task_id: str) -> None:
    async def go(db: AsyncSession) -> None:
        for status in (TaskStatus.IN_PROGRESS, TaskStatus.DONE):
            await leases.set_task_status(db, OWNER, task_id, status, None, settings=settings)

    run_db(settings, go)


async def _link(db: AsyncSession, task_id: str, depends_on: str) -> None:
    patch = board_tasks.TaskPatch(depends_on=[depends_on])
    await board_tasks.update_task(db, OWNER, task_id, patch)


def _links(settings: Settings) -> set[tuple[str, str]]:
    rows = fetch(settings, "SELECT task_id, depends_on FROM task_dependencies")
    return {(row.task_id, row.depends_on) for row in rows}


def _related(client: TestClient, task_id: str) -> dict[str, Any]:
    response = client.get(f"/api/tasks/{task_id}/related")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _ids(tasks: list[dict[str, Any]]) -> list[str]:
    return [task["task_id"] for task in tasks]


# --- the order, pure ----------------------------------------------------------------


def test_a_task_comes_after_everything_it_waits_for() -> None:
    edges = [("d", "b"), ("d", "c"), ("b", "a"), ("c", "a")]
    assert order_of_work(["d", "c", "b", "a"], edges) == ["a", "c", "b", "d"]


def test_unlinked_tasks_keep_their_order_and_foreign_edges_are_ignored() -> None:
    assert order_of_work(["x", "y"], [("x", "elsewhere")]) == ["x", "y"]


def test_a_cycle_loses_no_task() -> None:
    assert order_of_work(["a", "b", "c"], [("a", "b"), ("b", "a")]) == ["c", "a", "b"]


def test_through_names_the_step_nearest_to_the_task() -> None:
    # t waits for b, b for a; t waits for c directly and through b.
    edges = [("t", "b"), ("b", "a"), ("t", "c"), ("b", "c")]
    assert through("t", edges) == {"b": None, "c": None, "a": "b"}


# --- several dependencies ------------------------------------------------------------


def test_every_dependency_must_be_done_before_a_session_gets_the_task(settings: Settings) -> None:
    add_session(settings)
    add_session(settings, "s2")
    first = create(settings, title="first")
    second = create(settings, title="second")
    last = create(settings, title="last", depends_on=[first, second])

    with pytest.raises(Conflict, match="not done"):
        assign(settings, last)
    assign(settings, first, "s2")
    _finish(settings, first)
    with pytest.raises(Conflict, match=second):
        assign(settings, last)
    assign(settings, second, "s2")
    _finish(settings, second)
    assign(settings, last)


def test_a_patch_replaces_the_list_and_an_empty_one_clears_it(settings: Settings) -> None:
    a, b, c = (create(settings, title=t) for t in "abc")
    task = create(settings, depends_on=[a, b, a])
    assert _links(settings) == {(task, a), (task, b)}

    _patch(settings, task, depends_on=[b, c])
    assert _links(settings) == {(task, b), (task, c)}
    _patch(settings, task, title="renamed")
    assert _links(settings) == {(task, b), (task, c)}
    _patch(settings, task, depends_on=[])
    assert _links(settings) == set()
    with pytest.raises(Invalid, match="cannot be cleared"):
        _patch(settings, task, depends_on=None)


def test_a_cycle_through_several_tasks_is_refused_and_changes_nothing(settings: Settings) -> None:
    a = create(settings, title="a")
    other = create(settings, title="other")
    b = create(settings, title="b", depends_on=[a, other])
    c = create(settings, title="c", depends_on=[b])
    before = _links(settings)

    for depends_on in ([a], [b], [other, c]):
        with pytest.raises(Invalid, match="cannot depend on itself"):
            _patch(settings, a, depends_on=depends_on)
    assert _links(settings) == before


def test_an_unknown_task_among_the_dependencies_is_not_found(settings: Settings) -> None:
    a = create(settings)
    task = create(settings)
    with pytest.raises(NotFound, match="nope"):
        _patch(settings, task, depends_on=[a, "nope"])
    assert _links(settings) == set()


def test_two_edits_that_share_no_task_never_close_a_circle(settings: Settings) -> None:
    """b waits for c and d for a. Adding a -> b and c -> d touches four
    different rows, so only the lock of the whole graph makes one wait."""
    c, a = create(settings, title="c"), create(settings, title="a")
    b = create(settings, title="b", depends_on=[c])
    d = create(settings, title="d", depends_on=[a])

    raised = race_behind(settings, lambda db: _link(db, a, b), lambda db: _link(db, c, d))

    assert isinstance(raised, Invalid), raised
    assert _links(settings) == {(b, c), (d, a), (a, b)}


def test_a_waiting_edit_sees_the_link_the_first_one_wrote(settings: Settings) -> None:
    a, b = create(settings, title="a"), create(settings, title="b")

    raised = race_behind(settings, lambda db: _link(db, a, b), lambda db: _link(db, b, a))

    assert isinstance(raised, Invalid), raised
    assert _links(settings) == {(a, b)}


# --- the API --------------------------------------------------------------------------


def test_the_api_says_what_a_task_waits_for(user_client: TestClient, settings: Settings) -> None:
    add_session(settings)
    done = create(settings, title="done one")
    assign(settings, done)
    _finish(settings, done)
    open_ = create(settings, title="open one")

    body = {"title": "t", "brief": "b", "depends_on": [open_, done]}
    task = user_client.post("/api/tasks", json=body).json()

    # In the order the tasks were made, however they were sent.
    assert task["depends_on"] == [done, open_]
    assert task["waiting_for"] == [{"task_id": open_, "title": "open one", "status": "queued"}]
    listed = {t["task_id"]: t for t in user_client.get("/api/tasks").json()}
    assert listed[task["task_id"]]["waiting_for"] == task["waiting_for"]
    assert (listed[open_]["depends_on"], listed[open_]["waiting_for"]) == ([], [])


@pytest.mark.parametrize(
    "depends_on", ["one-id", [""], ["x" * 201], [f"t{n}" for n in range(21)], [None], ["a\x00b"]]
)
def test_a_malformed_list_is_422(user_client: TestClient, depends_on: Any) -> None:
    body = {"title": "t", "brief": "b", "depends_on": depends_on}
    assert user_client.post("/api/tasks", json=body).status_code == 422


def test_related_lists_the_whole_chain_in_working_order(
    user_client: TestClient, settings: Settings
) -> None:
    root = create(settings, title="root")
    side = create(settings, title="side")
    middle = create(settings, title="middle", depends_on=[root])
    task = create(settings, title="this", depends_on=[middle, side])
    after = create(settings, title="after", depends_on=[task])
    last = create(settings, title="last", depends_on=[after])
    create(settings, title="unrelated")
    # Shares a dependency, but neither comes before nor after.
    create(settings, title="sibling", depends_on=[root])

    related = _related(user_client, task)

    assert _ids(related["before"]) == [root, side, middle]
    assert [t["through"] for t in related["before"]] == [middle, None, None]
    assert _ids(related["after"]) == [after, last]
    assert [t["through"] for t in related["after"]] == [None, after]
    assert related["before"][0] | {"through": None} == {
        "task_id": root,
        "title": "root",
        "status": "queued",
        "created_at": related["before"][0]["created_at"],
        "through": None,
    }
    assert (related["filed_from"], related["filed"], related["truncated"]) == (None, [], False)


def test_related_says_when_it_was_cut_and_keeps_the_nearest(
    user_client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dependencies, "MAX_RELATED", 2)
    a = create(settings, title="a")
    b = create(settings, title="b", depends_on=[a])
    c = create(settings, title="c", depends_on=[b])
    d = create(settings, title="d", depends_on=[c])

    related = _related(user_client, d)
    assert (_ids(related["before"]), related["truncated"]) == ([b, c], True)
    assert _related(user_client, c)["truncated"] is False


def test_related_needs_the_login_and_a_task(client: TestClient, user_client: TestClient) -> None:
    assert user_client.get("/api/tasks/nope/related").status_code == 404
    token = enroll_machine(user_client)
    user_client.cookies.clear()
    path = "/api/tasks/nope/related"
    assert user_client.get(path).status_code == 401
    headers = {"Authorization": f"Bearer {token}"}
    assert user_client.get(path, headers=headers).status_code == 401


# --- tasks a session files ------------------------------------------------------------


def _file(settings: Settings, session_id: str = "s1", **fields: Any) -> str:
    session = dataclasses.replace(session_principal(session_id), project_id="p1")
    filed = board_tasks.FiledTask(title="Found it", brief="Outside my task.", **fields)

    async def go(db: AsyncSession) -> str:
        return (await board_tasks.file_task(db, session, filed, settings=settings)).task_id

    return run_db(settings, go)


def test_a_filed_task_is_linked_to_the_task_its_session_held(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings)
    add_session(settings, project_id="p1")
    held = create(settings, project_id="p1", title="held")
    assign(settings, held)
    filed = _file(settings)

    assert _ids(_related(user_client, held)["filed"]) == [filed]
    origin = _related(user_client, filed)["filed_from"]
    assert (origin["task_id"], origin["title"]) == (held, "held")

    # Deleting the origin leaves the filed task, without the link.
    _finish(settings, held)
    assert user_client.delete(f"/api/tasks/{held}").status_code == 204
    assert _related(user_client, filed)["filed_from"] is None


def test_filing_never_waits_for_the_sessions_row(settings: Settings) -> None:
    """Ingest and archiving lock the session, then the task it holds. Filing
    locks that task, so waiting for the session too would be a deadlock."""
    add_project(settings)
    add_session(settings, project_id="p1")
    held = create(settings, project_id="p1")
    assign(settings, held)
    session = dataclasses.replace(session_principal("s1"), project_id="p1")
    filed = board_tasks.FiledTask(title="Found it", brief="Outside my task.")

    async def file_it(db: AsyncSession) -> None:
        await board_tasks.file_task(db, session, filed, settings=settings)

    async def archiving(db: AsyncSession) -> None:
        await db.execute(text("SELECT 1 FROM sessions WHERE session_id = 's1' FOR UPDATE"))
        async with asyncio.timeout(10):  # a deadline for a hang, not a measurement
            await in_db(settings, file_it)
        await board_tasks.lock_task(db, held)

    run_db(settings, archiving)
    assert len(fetch(settings, "SELECT 1 FROM tasks WHERE origin_task_id = :t", t=held)) == 1


def test_a_delete_is_not_blocked_by_an_edit_that_waits_for_it(settings: Settings) -> None:
    """Deleting a task clears the origin of the tasks filed from it, so it
    needs their rows. An edit of such a task that names the one being deleted
    must therefore wait before it locks its own row, or both wait for ever."""
    add_project(settings)
    add_session(settings, project_id="p1")
    origin = create(settings, project_id="p1")
    assign(settings, origin)
    filed = _file(settings)
    _finish(settings, origin)

    async def deleting(db: AsyncSession) -> BaseException | None:
        await board_tasks.lock_task(db, origin)  # the delete's first step
        editing = asyncio.create_task(in_db(settings, lambda other: _link(other, filed, origin)))
        await until_a_write_waits(db)
        await deletion.delete_task(db, OWNER, origin)
        await db.commit()
        [raised] = await asyncio.gather(editing, return_exceptions=True)
        return raised

    assert isinstance(run_db(settings, deleting), NotFound)
    assert _links(settings) == set()


def test_a_session_orders_only_tasks_of_its_own_project(settings: Settings) -> None:
    add_project(settings)
    add_project(settings, "p2", "other")
    add_session(settings, project_id="p1")
    own = create(settings, project_id="p1")
    foreign = create(settings, project_id="p2")
    nobodys = create(settings)

    filed = _file(settings, depends_on=[own])
    assert _links(settings) == {(filed, own)}
    messages = []
    for hidden in (foreign, nobodys, "nope"):
        with pytest.raises(NotFound) as raised:
            _file(settings, depends_on=[own, hidden])
        messages.append(str(raised.value).replace(hidden, "ID"))
    # A task of another project answers exactly like one that does not exist.
    assert len(set(messages)) == 1


# --- the migration ----------------------------------------------------------------------


def test_the_one_dependency_a_task_had_survives_the_migration_both_ways(
    settings: Settings,
) -> None:
    a = create(settings, title="a")
    b = create(settings, title="b", depends_on=[a])
    c = create(settings, title="c", depends_on=[b, a])
    try:
        run_migrations(settings.database_url, "0053", downgrade=True)
        old = {r.task_id: r.depends_on for r in fetch(settings, "SELECT * FROM tasks")}
        # One column holds one task: the oldest is kept.
        assert old == {a: None, b: a, c: a}
    finally:
        run_migrations(settings.database_url, "head")
    assert _links(settings) == {(b, a), (c, a)}
