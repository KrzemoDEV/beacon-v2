"""GET /api/tasks/counts (true totals) and the board's result excerpt."""

from fastapi.testclient import TestClient

from beacon.config import Settings
from tests.ai_helpers import execute
from tests.board_helpers import add_project

ZERO = {
    "queued": 0,
    "assigned": 0,
    "in_progress": 0,
    "blocked": 0,
    "review": 0,
    "done": 0,
    "failed": 0,
    "cancelled": 0,
}


def _insert(settings: Settings, count: int, status: str, project_id: str | None) -> None:
    """``count`` tasks straight into the table: the API would take a request each."""
    execute(
        settings,
        "INSERT INTO tasks (task_id, title, brief, status, project_id, created_at, updated_at, "
        "created_by_kind, created_by_id) "
        "SELECT CAST(:prefix AS text) || n, 't', 'b', CAST(:status AS text), "
        "CAST(:project AS text), now(), now(), 'human', 'owner' "
        "FROM generate_series(1, :count) AS n",
        prefix=f"{status}-{project_id}-",
        status=status,
        project=project_id,
        count=count,
    )


def test_no_tasks_counts_zero_everywhere(user_client: TestClient) -> None:
    response = user_client.get("/api/tasks/counts")
    assert response.status_code == 200
    assert response.json() == {"by_status": ZERO, "by_project": []}


def test_counts_are_true_totals_past_the_lists_cap(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "billing")
    add_project(settings, "p2", "panel")
    _insert(settings, 520, "done", "p1")
    _insert(settings, 3, "queued", "p1")
    _insert(settings, 2, "failed", "p2")
    _insert(settings, 1, "blocked", None)

    # The list stops at 500; the counts do not.
    assert len(user_client.get("/api/tasks").json()) == 500
    counts = user_client.get("/api/tasks/counts").json()

    assert counts["by_status"] == {**ZERO, "done": 520, "queued": 3, "failed": 2, "blocked": 1}
    assert counts["by_project"] == [
        {"project_id": "p1", "by_status": {**ZERO, "done": 520, "queued": 3}},
        {"project_id": "p2", "by_status": {**ZERO, "failed": 2}},
        {"project_id": None, "by_status": {**ZERO, "blocked": 1}},
    ]


def test_counts_need_the_login(client: TestClient) -> None:
    assert client.get("/api/tasks/counts").status_code == 401


def test_the_summary_carries_the_start_of_the_result_on_one_line(
    user_client: TestClient,
) -> None:
    task = user_client.post("/api/tasks", json={"title": "t", "brief": "b"}).json()
    [listed] = user_client.get("/api/tasks").json()
    assert listed["result_excerpt"] is None

    reason = "Blocked:\n\n  the staging   API key is missing.  " + "x" * 300
    user_client.post(
        f"/api/tasks/{task['task_id']}/status", json={"status": "cancelled", "result": reason}
    )
    [listed] = user_client.get("/api/tasks").json()
    excerpt = listed["result_excerpt"]
    assert excerpt.startswith("Blocked: the staging API key is missing. xxx")
    assert len(excerpt) == 200 and excerpt.endswith("…")
    assert "result" not in listed  # the full text stays on the detail

    short = user_client.post("/api/tasks", json={"title": "t2", "brief": "b"}).json()
    user_client.post(
        f"/api/tasks/{short['task_id']}/status", json={"status": "cancelled", "result": " dup "}
    )
    detail = user_client.get(f"/api/tasks/{short['task_id']}").json()
    assert detail["result_excerpt"] == "dup"
