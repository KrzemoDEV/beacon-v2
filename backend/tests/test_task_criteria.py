"""Acceptance criteria on the board: the owner's checks (PUT .../criteria/{n}),
the session's ticks (MCP task_report) and what edits and new attempts do to them."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import PASSWORD, enroll_machine, post_event
from tests.test_mcp import call_tool

ACCEPTANCE = "Done when:\n- [ ] tests pass\n- [ ] docs updated\n- [ ] no new warnings"


def _task(client: TestClient, acceptance: str = ACCEPTANCE) -> dict[str, Any]:
    response = client.post(
        "/api/tasks", json={"title": "Fix it", "brief": "Fix the bug.", "acceptance": acceptance}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _check(
    client: TestClient, task: dict[str, Any], n: int, checked: bool = True
) -> dict[str, Any]:
    sha = task["criteria"][n - 1]["text_sha"]
    response = client.put(
        f"/api/tasks/{task['task_id']}/criteria/{n}", json={"checked": checked, "text_sha": sha}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _ticks(task: dict[str, Any]) -> list[tuple[int, bool, bool]]:
    """(n, session ticked, owner checked) per criterion."""
    return [
        (c["n"], c["session_checked_at"] is not None, c["owner_checked_at"] is not None)
        for c in task["criteria"]
    ]


def _report(client: TestClient, token: str, criteria_met: list[int], session: str = "s-1") -> Any:
    return call_tool(
        client,
        token,
        "task_report",
        {"outcome": "blocked", "result": "Need a key.", "criteria_met": criteria_met},
        headers={"X-Beacon-Session": session},
    )


def test_a_task_lists_its_criteria_unticked(user_client: TestClient) -> None:
    task = _task(user_client)
    assert [(c["n"], c["text"]) for c in task["criteria"]] == [
        (1, "tests pass"),
        (2, "docs updated"),
        (3, "no new warnings"),
    ]
    assert _ticks(task) == [(1, False, False), (2, False, False), (3, False, False)]
    [summary] = user_client.get("/api/tasks").json()
    assert (summary["criteria_total"], summary["criteria_owner_checked"]) == (3, 0)
    assert "criteria" not in summary


def test_the_owner_checks_and_unchecks_a_criterion(user_client: TestClient) -> None:
    task = _task(user_client)
    checked = _check(user_client, task, 2)
    assert _ticks(checked) == [(1, False, False), (2, False, True), (3, False, False)]
    again = _check(user_client, checked, 2)
    assert again["criteria"][1]["owner_checked_at"] == checked["criteria"][1]["owner_checked_at"]
    [summary] = user_client.get("/api/tasks").json()
    assert summary["criteria_owner_checked"] == 1

    unchecked = _check(user_client, checked, 2, checked=False)
    assert _ticks(unchecked) == [(1, False, False), (2, False, False), (3, False, False)]

    audit = [
        r for r in user_client.get("/api/audit").json() if r["action"] == "task.criteria_check"
    ]
    # Two changes; the repeated check changed nothing and wrote nothing.
    assert [(r["actor_kind"], r["target"]) for r in audit] == [("human", task["task_id"])] * 2


def test_a_check_on_a_changed_text_is_409(user_client: TestClient) -> None:
    task = _task(user_client)
    stale_sha = task["criteria"][1]["text_sha"]
    path = f"/api/tasks/{task['task_id']}"
    user_client.patch(path, json={"acceptance": "- [ ] tests pass\n- [ ] docs rewritten"})

    response = user_client.put(f"{path}/criteria/2", json={"checked": True, "text_sha": stale_sha})
    assert response.status_code == 409
    assert response.json()["code"] == "criteria_changed"
    assert (
        user_client.put(
            f"{path}/criteria/9", json={"checked": True, "text_sha": stale_sha}
        ).status_code
        == 404
    )
    assert (
        user_client.put(
            f"{path}/criteria/1", json={"checked": True, "text_sha": "not-a-sha"}
        ).status_code
        == 422
    )


def test_an_edit_keeps_the_ticks_of_unchanged_criteria_only(user_client: TestClient) -> None:
    task = _task(user_client)
    for n in (1, 2, 3):
        task = _check(user_client, task, n)

    edited = user_client.patch(
        f"/api/tasks/{task['task_id']}",
        json={
            "acceptance": "- [ ] lint is clean\n- [x] tests pass\n- [ ] docs rewritten\n"
            "- [ ] no new warnings"
        },
    ).json()

    assert [(c["text"], c["owner_checked_at"] is not None) for c in edited["criteria"]] == [
        ("lint is clean", False),
        ("tests pass", True),
        ("docs rewritten", False),
        ("no new warnings", True),
    ]
    cleared = user_client.patch(f"/api/tasks/{task['task_id']}", json={"acceptance": None}).json()
    assert cleared["criteria"] == []
    restored = user_client.patch(
        f"/api/tasks/{task['task_id']}", json={"acceptance": ACCEPTANCE}
    ).json()
    assert _ticks(restored) == [(1, False, False), (2, False, False), (3, False, False)]


@pytest.fixture
def board(settings: Settings) -> Iterator[TestClient]:
    """Briefs on (a claim hands the brief over), logged in."""
    with TestClient(create_app(settings.model_copy(update={"directives_enabled": True}))) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


def _claimed(client: TestClient, token: str, session: str = "s-1") -> str:
    """A task pinned to mac-mini, claimed by ``session``: its brief is delivered."""
    post_event(client, machine="mac-mini", session_id=session)
    response = client.post(
        "/api/tasks",
        json={"title": "Fix it", "brief": "Fix.", "acceptance": ACCEPTANCE, "machine": "mac-mini"},
    )
    task_id: str = response.json()["task_id"]
    _claim(client, token, task_id, session)
    return task_id


def _claim(client: TestClient, token: str, task_id: str, session: str = "s-1") -> str:
    result = call_tool(
        client, token, "task_claim", {"task_id": task_id}, headers={"X-Beacon-Session": session}
    )
    assert not result.get("isError"), result
    instructions: str = result["structuredContent"]["instructions"]
    return instructions


def _error(result: dict[str, Any]) -> str:
    assert result.get("isError") is True, result
    text: str = result["content"][0]["text"]
    return text


def test_the_brief_numbers_the_criteria_as_the_board_does(board: TestClient) -> None:
    token = enroll_machine(board)
    post_event(board, machine="mac-mini", session_id="s-1")
    response = board.post(
        "/api/tasks",
        json={"title": "t", "brief": "b", "acceptance": ACCEPTANCE, "machine": "mac-mini"},
    )
    instructions = _claim(board, token, response.json()["task_id"])
    assert "Done when:\n- [1] tests pass\n- [2] docs updated\n- [3] no new warnings" in (
        instructions
    )
    assert "`criteria_met`" in instructions


def test_the_session_ticks_its_own_task_and_never_the_owners_column(board: TestClient) -> None:
    token = enroll_machine(board)
    task_id = _claimed(board, token)

    result = _report(board, token, [1, 3])
    assert not result.get("isError"), result
    detail = board.get(f"/api/tasks/{task_id}").json()
    assert _ticks(detail) == [(1, True, False), (2, False, False), (3, True, False)]
    assert detail["criteria_owner_checked"] == 0

    # A second report replaces the session's ticks.
    _report(board, token, [2])
    detail = board.get(f"/api/tasks/{task_id}").json()
    assert _ticks(detail) == [(1, False, False), (2, True, False), (3, False, False)]


def test_an_unknown_criterion_refuses_the_report(board: TestClient) -> None:
    token = enroll_machine(board)
    task_id = _claimed(board, token)

    assert "no acceptance criterion 4" in _error(_report(board, token, [1, 4]))
    detail = board.get(f"/api/tasks/{task_id}").json()
    assert detail["status"] == "in_progress"  # the whole report was refused
    assert _ticks(detail) == [(1, False, False), (2, False, False), (3, False, False)]


def test_the_sessions_numbers_are_those_of_its_brief(board: TestClient) -> None:
    """The owner edits the criteria while the session works: an item inserted
    on top must not turn the session's [1] into a criterion it never saw."""
    token = enroll_machine(board)
    task_id = _claimed(board, token)
    board.patch(
        f"/api/tasks/{task_id}",
        json={
            "acceptance": "- [ ] lint is clean\n- [ ] tests pass\n- [ ] docs rewritten\n"
            "- [ ] no new warnings"
        },
    )

    result = _report(board, token, [1, 3])
    assert not result.get("isError"), result
    detail = board.get(f"/api/tasks/{task_id}").json()
    # "tests pass" and "no new warnings", at their new numbers.
    assert _ticks(detail) == [
        (1, False, False),
        (2, True, False),
        (3, False, False),
        (4, True, False),
    ]

    # Its [2] ("docs updated") was reworded since the brief: refused.
    assert "criterion 2 was edited or removed" in _error(_report(board, token, [1, 2]))


def test_without_a_delivered_brief_there_is_nothing_to_tick(board: TestClient) -> None:
    token = enroll_machine(board)
    post_event(board, machine="mac-mini", session_id="s-1")
    task = _task(board)
    # The operator assigns; no hook has carried the brief yet.
    board.post(f"/api/tasks/{task['task_id']}/assign", json={"session_id": "s-1"})

    assert "delivered no brief" in _error(_report(board, token, [1]))
    assert not _report(board, token, []).get("isError")


def test_a_session_cannot_tick_another_sessions_task(board: TestClient) -> None:
    token = enroll_machine(board)
    task_id = _claimed(board, token, session="s-2")
    post_event(board, machine="mac-mini", session_id="s-1")

    assert "holds no task" in _error(_report(board, token, [1], session="s-1"))
    detail = board.get(f"/api/tasks/{task_id}").json()
    assert _ticks(detail)[0] == (1, False, False)


def test_a_new_attempt_clears_the_sessions_ticks_and_keeps_the_owners(
    board: TestClient,
) -> None:
    token = enroll_machine(board)
    task_id = _claimed(board, token)
    _report(board, token, [1, 2])
    _check(board, board.get(f"/api/tasks/{task_id}").json(), 3)

    board.post(f"/api/tasks/{task_id}/release")
    _claim(board, token, task_id)
    detail = board.get(f"/api/tasks/{task_id}").json()
    assert _ticks(detail) == [(1, False, False), (2, False, False), (3, False, True)]
