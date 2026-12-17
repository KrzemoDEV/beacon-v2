"""The MCP tool task_spec_generate: a session asks for the spec of its own
task, or of a queued task of its project, and of no other task."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.main import create_app
from tests.board_helpers import add_project, fetch
from tests.conftest import PASSWORD, enroll_machine, post_event
from tests.spec_helpers import audit_actions
from tests.test_mcp import call_tool, rpc

SESSION = {"X-Beacon-Session": "s-1"}
BRIEF = {"title": "Retry webhooks", "brief": "A 503 drops the webhook; retry with backoff."}
# The project the test session lands in (see post_event).
MINE = "p-default"


@pytest.fixture
def board(ai_settings: Settings) -> Iterator[TestClient]:
    on = ai_settings.model_copy(update={"directives_enabled": True})
    with TestClient(create_app(on)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


@pytest.fixture
def token(board: TestClient) -> str:
    return enroll_machine(board)


def _task(board: TestClient, project_id: str = MINE) -> str:
    response = board.post("/api/tasks", json={**BRIEF, "project_id": project_id})
    assert response.status_code == 201, response.text
    task_id: str = response.json()["task_id"]
    return task_id


def _generate(board: TestClient, token: str, **arguments: Any) -> dict[str, Any]:
    return call_tool(board, token, "task_spec_generate", arguments, headers=SESSION)


def _error(result: dict[str, Any]) -> str:
    assert result.get("isError") is True, result
    text: str = result["content"][0]["text"]
    return text


def _generations(settings: Settings, task_id: str) -> int:
    return len(fetch(settings, "SELECT 1 FROM task_specs WHERE task_id = :t", t=task_id))


def test_the_tool_is_offered_only_with_ai_on(
    board: TestClient, token: str, user_client: TestClient
) -> None:
    on = {t["name"] for t in rpc(board, token, "tools/list").json()["result"]["tools"]}
    assert "task_spec_generate" in on

    off_token = enroll_machine(user_client, name="other-box")
    off = {t["name"] for t in rpc(user_client, off_token, "tools/list").json()["result"]["tools"]}
    assert "task_spec_generate" not in off


def test_without_an_id_it_generates_for_the_task_the_session_holds(
    board: TestClient, token: str, ai_settings: Settings
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    held = _task(board)
    assert board.post(f"/api/tasks/{held}/assign", json={"session_id": "s-1"}).status_code == 200

    result = _generate(board, token)

    assert not result.get("isError"), result
    out = result["structuredContent"]
    assert (out["task_id"], out["status"]) == (held, "queued")
    assert _generations(ai_settings, held) == 1
    assert "task.spec_generate" in audit_actions(ai_settings)


def test_with_an_id_it_generates_for_a_queued_task_of_the_sessions_project(
    board: TestClient, token: str, ai_settings: Settings
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    queued = _task(board)

    result = _generate(board, token, task_id=queued)

    assert not result.get("isError"), result
    assert result["structuredContent"]["task_id"] == queued
    assert _generations(ai_settings, queued) == 1


def test_a_task_of_another_project_is_refused_as_if_it_did_not_exist(
    board: TestClient, token: str, ai_settings: Settings
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    add_project(ai_settings, "p-other", "other")
    foreign = _task(board, "p-other")

    refused = _error(_generate(board, token, task_id=foreign))

    assert "in this session's project" in refused
    assert _generations(ai_settings, foreign) == 0


def test_a_task_that_is_not_queued_and_not_held_is_refused(
    board: TestClient, token: str, ai_settings: Settings
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    post_event(board, machine="mac-mini", session_id="s-2")
    theirs = _task(board)
    assert board.post(f"/api/tasks/{theirs}/assign", json={"session_id": "s-2"}).status_code == 200

    assert "queued task or the one it holds" in _error(_generate(board, token, task_id=theirs))
    assert _generations(ai_settings, theirs) == 0


def test_without_an_id_a_session_that_holds_no_task_is_refused(
    board: TestClient, token: str
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")

    assert "holds no task" in _error(_generate(board, token))


def test_a_running_generation_is_not_doubled(
    board: TestClient, token: str, ai_settings: Settings
) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    queued = _task(board)
    assert not _generate(board, token, task_id=queued).get("isError")

    assert "already being generated" in _error(_generate(board, token, task_id=queued))
    assert _generations(ai_settings, queued) == 1


def test_the_tool_needs_a_session(board: TestClient, token: str) -> None:
    post_event(board, machine="mac-mini", session_id="s-1")
    queued = _task(board)

    result = call_tool(board, token, "task_spec_generate", {"task_id": queued})

    assert "needs a session" in _error(result)
