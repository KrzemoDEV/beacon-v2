"""The MCP tools task_board and task_get: a session sees its own project's
board, including what it filed, and never another project's tasks."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.main import create_app
from tests.board_helpers import add_project, add_session
from tests.conftest import PASSWORD, enroll_machine, post_event
from tests.test_mcp import call_tool

A = {"X-Beacon-Session": "s-a"}
B = {"X-Beacon-Session": "s-b"}


@pytest.fixture
def board(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings.model_copy(update={"directives_enabled": True}))) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


@pytest.fixture
def token(board: TestClient, settings: Settings) -> str:
    token = enroll_machine(board)
    # Session s-a in the default project (A), s-b in project B, same machine.
    post_event(board, machine="mac-mini", session_id="s-a")
    add_project(settings, "p-b", "proj-b")
    add_session(settings, "s-b", machine="mac-mini", project_id="p-b")
    return token


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert not result.get("isError"), result
    content: dict[str, Any] = result["structuredContent"]
    return content


def _task(client: TestClient, title: str, **fields: Any) -> str:
    response = client.post("/api/tasks", json={"title": title, "brief": f"Do {title}.", **fields})
    assert response.status_code == 201, response.text
    task_id: str = response.json()["task_id"]
    return task_id


def test_a_session_sees_its_own_project_only_even_with_pinned_tasks_of_another(
    board: TestClient, token: str
) -> None:
    filed = _ok(
        call_tool(
            board,
            token,
            "task_create",
            {"title": "F1 gap", "brief": "A missing test.", "acceptance": "test passes"},
            headers=A,
        )
    )["task_id"]
    human_a = _task(board, "human work in A", project_id="p-default")
    b_pinned = _task(board, "secret B work", project_id="p-b", machine="mac-mini")

    seen = _ok(call_tool(board, token, "task_board", headers=A))
    assert seen["project_id"] == "p-default"
    by_id = {t["task_id"]: t for t in seen["tasks"]}
    assert set(by_id) == {filed, human_a}
    assert by_id[filed]["status"] == "queued"
    assert by_id[filed]["filed_by_this_session"] is True
    assert by_id[human_a]["filed_by_this_session"] is False

    mine = _ok(call_tool(board, token, "task_board", {"filed_by_me": True}, headers=A))
    assert [t["task_id"] for t in mine["tasks"]] == [filed]
    found = _ok(call_tool(board, token, "task_board", {"query": "HUMAN"}, headers=A))
    assert [t["task_id"] for t in found["tasks"]] == [human_a]

    # The operator's state change shows up on the board and in the history.
    cancelled = board.post(f"/api/tasks/{filed}/status", json={"status": "cancelled"})
    assert cancelled.status_code == 200, cancelled.text
    seen = _ok(call_tool(board, token, "task_board", {"filed_by_me": True}, headers=A))
    assert seen["tasks"][0]["status"] == "cancelled"
    # Project B's session sees only B, and A's tasks are invisible to it.
    other = _ok(call_tool(board, token, "task_board", headers=B))
    assert [t["task_id"] for t in other["tasks"]] == [b_pinned]

    # Reading by id: own project's task works, another project's does not exist.
    read = _ok(call_tool(board, token, "task_get", {"task_id": filed}, headers=A))
    assert read["filed_by_this_session"] is True
    assert "A missing test." in read["text"] and "test passes" in read["text"]
    assert read["text"].startswith("A task on this project's Beacon board")
    assert read["status"] == "cancelled"
    assert [e["action"] for e in read["history"]][0] == "task.create"
    assert len(read["history"]) >= 2
    refused = call_tool(board, token, "task_get", {"task_id": b_pinned}, headers=A)
    assert refused.get("isError") is True
    assert "no task" in refused["content"][0]["text"]
    refused = call_tool(board, token, "task_get", {"task_id": filed}, headers=B)
    assert refused.get("isError") is True


def test_only_the_session_holding_a_task_is_told_its_branch(board: TestClient, token: str) -> None:
    """A session may read its task before any hook brought the brief."""
    task_id = _task(board, "branch work", project_id="p-default")
    branch = f"git switch -c beacon/{task_id} origin/main"
    post_event(board, machine="mac-mini", session_id="s-other")
    queued = _ok(call_tool(board, token, "task_get", {"task_id": task_id}, headers=A))
    assert branch not in queued["text"]

    assigned = board.post(f"/api/tasks/{task_id}/assign", json={"session_id": "s-a"})
    assert assigned.status_code == 200, assigned.text

    mine = _ok(call_tool(board, token, "task_get", {"task_id": task_id}, headers=A))
    assert branch in mine["text"]
    # After the fences: Beacon's own words, not the operator's.
    assert mine["text"].index(branch) > mine["text"].rindex(">>>")
    other = _ok(
        call_tool(
            board,
            token,
            "task_get",
            {"task_id": task_id},
            headers={"X-Beacon-Session": "s-other"},
        )
    )
    assert branch not in other["text"]


def test_the_board_needs_a_session(board: TestClient, token: str) -> None:
    result = call_tool(board, token, "task_board")
    assert result.get("isError") is True
