"""Execution specs through the panel's API: the routes, their refusals and
codes, attaching a draft on create, the owner's edit, and the board fields."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event

from beacon.config import Settings
from tests.board_helpers import add_project, fetch
from tests.conftest import enroll_machine
from tests.spec_helpers import (
    CONTENT,
    DRAFT,
    PROJECT,
    answering,
    audit_actions,
    configure,
    create_task,
    draft,
    edit_body,
    failing,
    generate,
    logged_in,
    run_job,
)

ROUTES = [
    ("POST", "/api/task-specs"),
    ("GET", "/api/task-specs/x"),
    ("PUT", "/api/task-specs/x"),
    ("POST", "/api/tasks/x/spec/generate"),
    ("DELETE", "/api/tasks/x/spec"),
]


@pytest.fixture
def on(ai_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return configure(ai_settings, monkeypatch)


@pytest.fixture
def panel(on: Settings) -> Iterator[TestClient]:
    with logged_in(on) as client:
        yield client


def detail(client: TestClient, task_id: str) -> dict[str, Any]:
    response = client.get(f"/api/tasks/{task_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def generated_task(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str]:
    """A task whose current spec is generated (CONTENT); (task_id, spec_id)."""
    answering(monkeypatch)
    task_id = create_task(client)["task_id"]
    spec_id = generate(client, task_id)["spec_id"]
    run_job(settings, spec_id)
    return task_id, spec_id


# --- who may call -------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), ROUTES, ids=[f"{m} {p}" for m, p in ROUTES])
def test_every_spec_route_needs_the_login(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path, json={}).status_code == 401


@pytest.mark.parametrize(("method", "path"), ROUTES, ids=[f"{m} {p}" for m, p in ROUTES])
def test_a_machine_token_reaches_no_spec_route(
    user_client: TestClient, method: str, path: str
) -> None:
    token = enroll_machine(user_client)
    user_client.cookies.clear()

    response = user_client.request(
        method, path, json={}, headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 401


# --- requesting a generation --------------------------------------------------------------


def test_a_draft_is_queued_with_its_job_and_audited(panel: TestClient, on: Settings) -> None:
    body = draft(panel)

    assert body["task_id"] is None
    assert body["project_id"] == PROJECT
    assert (body["status"], body["state"]) == ("queued", "generating")
    assert (body["model"], body["stale"], body["is_current"]) == ("test-orchestrator", False, False)
    assert panel.get(f"/api/task-specs/{body['spec_id']}").json() == body
    [job] = fetch(on, "SELECT payload, max_attempts FROM jobs WHERE kind = 'task_spec_generate'")
    assert job.payload == {
        "spec_id": body["spec_id"],
        "title": DRAFT["title"],
        "brief": DRAFT["brief"],
        "acceptance": DRAFT["acceptance"],
    }
    assert job.max_attempts == 1
    assert audit_actions(on) == ["task.spec_generate"]


def test_a_task_generation_shows_on_the_board_and_the_detail(panel: TestClient) -> None:
    task_id = create_task(panel)["task_id"]

    queued = generate(panel, task_id)

    assert (queued["task_id"], queued["state"]) == (task_id, "generating")
    shown = detail(panel, task_id)
    assert shown["spec"] == queued
    assert shown["spec_regeneration"] is None
    assert (shown["spec_status"], shown["spec_complexity"]) == ("queued", None)
    [card] = panel.get("/api/tasks").json()
    assert (card["spec_status"], card["spec_complexity"]) == ("queued", None)


def test_a_task_without_a_spec_shows_none(panel: TestClient) -> None:
    task_id = create_task(panel)["task_id"]

    shown = detail(panel, task_id)

    assert (shown["spec"], shown["spec_status"], shown["spec_complexity"]) == (None, None, None)


def test_a_second_generation_while_one_is_open_is_409(panel: TestClient) -> None:
    task_id = create_task(panel)["task_id"]
    generate(panel, task_id)

    response = panel.post(f"/api/tasks/{task_id}/spec/generate", json={"model": "test-strong"})

    assert response.status_code == 409
    assert response.json()["code"] == "spec_generating"


@pytest.mark.parametrize("route", ["draft", "task"])
def test_with_ai_off_a_generation_is_409_ai_off(
    user_client: TestClient, settings: Settings, route: str
) -> None:
    add_project(settings, PROJECT)
    task_id = create_task(user_client)["task_id"]
    path = "/api/task-specs" if route == "draft" else f"/api/tasks/{task_id}/spec/generate"
    body = DRAFT if route == "draft" else {"model": "test-orchestrator"}

    response = user_client.post(path, json=body)

    assert response.status_code == 409
    assert response.json()["code"] == "ai_off"


@pytest.mark.parametrize("route", ["draft", "task"])
def test_a_model_that_is_not_offered_is_422(panel: TestClient, route: str) -> None:
    task_id = create_task(panel)["task_id"]
    path = "/api/task-specs" if route == "draft" else f"/api/tasks/{task_id}/spec/generate"
    body = {**DRAFT, "model": "test-embed"} if route == "draft" else {"model": "test-embed"}

    response = panel.post(path, json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_model"


def test_an_openrouter_model_without_the_spec_purpose_is_refused_up_front(
    on: Settings,
) -> None:
    remote = on.model_copy(
        update={
            "openrouter_api_key": SecretStr("sk-or-test"),
            "openrouter_models": "vendor/remote-model",
            "openrouter_purposes": "beacon.chat",
        }
    )
    with logged_in(remote) as client:
        task_id = create_task(client)["task_id"]
        response = client.post(
            f"/api/tasks/{task_id}/spec/generate", json={"model": "vendor/remote-model"}
        )

    # Refused before anything is queued, not failed later by the worker.
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_model"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({**DRAFT, "project_id": "nope"}, 404, None),
        ({**DRAFT, "brief": "  "}, 422, None),
        ({**DRAFT, "title": "x" * 201}, 422, None),
        ({**DRAFT, "surprise": 1}, 422, None),
        ({key: value for key, value in DRAFT.items() if key != "model"}, 422, None),
    ],
    ids=["unknown-project", "blank-brief", "long-title", "unknown-field", "no-model"],
)
def test_a_bad_draft_request_is_refused(
    panel: TestClient, body: dict[str, Any], status: int, code: str | None
) -> None:
    response = panel.post("/api/task-specs", json=body)

    assert response.status_code == status
    assert response.json().get("code") == code


def test_a_draft_of_an_archived_project_is_409(panel: TestClient, on: Settings) -> None:
    fetch(on, "UPDATE projects SET archived_at = now() RETURNING 1")

    response = panel.post("/api/task-specs", json=DRAFT)

    assert response.status_code == 409
    assert response.json()["code"] == "project_archived"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/task-specs/nope"),
        ("PUT", "/api/task-specs/nope"),
        ("POST", "/api/tasks/nope/spec/generate"),
        ("DELETE", "/api/tasks/nope/spec"),
    ],
)
def test_an_unknown_spec_or_task_is_404(panel: TestClient, method: str, path: str) -> None:
    body = edit_body() if method == "PUT" else {"model": "test-orchestrator"}

    assert panel.request(method, path, json=body).status_code == 404


# --- a generated spec ---------------------------------------------------------------------


def test_a_done_generation_becomes_the_current_spec(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, spec_id = generated_task(panel, on, monkeypatch)

    spec = detail(panel, task_id)["spec"]

    assert spec["spec_id"] == spec_id
    assert (spec["status"], spec["state"], spec["is_current"]) == ("done", "generated", True)
    assert (spec["complexity"], spec["model_tier"]) == ("M", "standard")
    assert spec["suggested_model"] == "test-orchestrator"
    assert spec["approach"] == CONTENT.approach
    assert spec["sources"] == [s.model_dump() for s in CONTENT.sources]
    assert (spec["stale"], spec["error"], spec["edited_at"]) == (False, None, None)
    [card] = panel.get("/api/tasks").json()
    assert (card["spec_status"], card["spec_complexity"]) == ("done", "M")


def test_a_spec_goes_stale_when_the_brief_changes(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _ = generated_task(panel, on, monkeypatch)

    panel.patch(f"/api/tasks/{task_id}", json={"brief": "Retry them, but only three times."})

    assert detail(panel, task_id)["spec"]["stale"] is True


def test_the_owner_edits_the_current_spec(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, spec_id = generated_task(panel, on, monkeypatch)

    response = panel.put(
        f"/api/task-specs/{spec_id}", json=edit_body(complexity="L", risks=["load spikes"])
    )

    assert response.status_code == 200, response.text
    spec = response.json()
    assert (spec["state"], spec["complexity"], spec["risks"]) == ("edited", "L", ["load spikes"])
    # The tier follows the complexity: L is strong.
    assert (spec["model_tier"], spec["suggested_model"]) == ("strong", "test-strong")
    assert spec["edited_at"] is not None and spec["edited_by_id"] == "owner"
    assert spec["sources"] == [s.model_dump() for s in CONTENT.sources]
    assert detail(panel, task_id)["spec_complexity"] == "L"
    assert audit_actions(on)[-1] == "task.spec_edit"


@pytest.mark.parametrize(
    "fields",
    [
        {"complexity": "XXL"},
        {"approach": ["x" * 1001]},
        {"tests": ["one"] * 21},
        {"risks": [""]},
        {"complexity_reason": "x" * 501},
        {"sources": []},
        {"model_tier": "fast"},
    ],
    ids=["complexity", "long-item", "many-items", "empty-item", "long-reason", "sources", "tier"],
)
def test_an_edit_beyond_the_caps_or_the_editable_fields_is_422(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any]
) -> None:
    _, spec_id = generated_task(panel, on, monkeypatch)

    assert panel.put(f"/api/task-specs/{spec_id}", json=edit_body(**fields)).status_code == 422


def test_a_spec_still_generating_cannot_be_edited(panel: TestClient) -> None:
    spec_id = generate(panel, create_task(panel)["task_id"])["spec_id"]

    response = panel.put(f"/api/task-specs/{spec_id}", json=edit_body())

    assert response.status_code == 409
    assert response.json()["code"] == "spec_not_editable"


def test_while_a_regeneration_is_open_the_current_spec_cannot_be_edited(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, spec_id = generated_task(panel, on, monkeypatch)
    generate(panel, task_id)

    response = panel.put(f"/api/task-specs/{spec_id}", json=edit_body())

    assert response.status_code == 409
    assert response.json()["code"] == "spec_generating"


def test_regenerating_over_the_owners_edits_needs_replace_edits(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, first = generated_task(panel, on, monkeypatch)
    panel.put(f"/api/task-specs/{first}", json=edit_body(risks=["mine"]))

    refused = panel.post(f"/api/tasks/{task_id}/spec/generate", json={"model": "test-strong"})
    second = generate(panel, task_id, model="test-strong", replace_edits=True)

    assert refused.status_code == 409
    assert refused.json()["code"] == "spec_edited"
    # Until the new spec is done, the edited one stays.
    shown = detail(panel, task_id)
    assert (shown["spec"]["spec_id"], shown["spec"]["state"]) == (first, "edited")
    assert shown["spec_regeneration"]["spec_id"] == second["spec_id"]
    assert shown["spec_status"] == "queued"

    run_job(on, second["spec_id"])

    shown = detail(panel, task_id)
    assert (shown["spec"]["spec_id"], shown["spec"]["state"]) == (second["spec_id"], "generated")
    assert shown["spec"]["model"] == "test-strong"
    assert shown["spec_regeneration"] is None
    # The earlier generation is history: no longer current, so not editable.
    old = panel.put(f"/api/task-specs/{first}", json=edit_body())
    assert old.status_code == 409
    assert old.json()["code"] == "spec_not_editable"


def test_a_failed_regeneration_keeps_the_current_spec(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, first = generated_task(panel, on, monkeypatch)
    failing(monkeypatch)
    second = generate(panel, task_id)["spec_id"]

    run_job(on, second)

    shown = detail(panel, task_id)
    assert shown["spec"]["spec_id"] == first
    assert shown["spec_regeneration"]["spec_id"] == second
    assert shown["spec_regeneration"]["state"] == "failed"
    [card] = panel.get("/api/tasks").json()
    assert (card["spec_status"], card["spec_complexity"]) == ("failed", "M")


def test_deleting_a_tasks_spec_removes_every_generation_once(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id, _ = generated_task(panel, on, monkeypatch)
    generate(panel, task_id)

    first = panel.delete(f"/api/tasks/{task_id}/spec")
    again = panel.delete(f"/api/tasks/{task_id}/spec")

    assert (first.status_code, again.status_code) == (204, 204)
    shown = detail(panel, task_id)
    assert (shown["spec"], shown["spec_regeneration"], shown["spec_status"]) == (None, None, None)
    assert fetch(on, "SELECT spec_id FROM task_specs") == []
    assert audit_actions(on).count("task.spec_delete") == 1


# --- attaching a draft on create ----------------------------------------------------------


def test_a_done_draft_is_attached_to_the_task_created_with_it(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(monkeypatch)
    spec_id = draft(panel)["spec_id"]
    run_job(on, spec_id)

    task = create_task(panel, spec_id=spec_id)

    spec = task["spec"]
    assert (spec["spec_id"], spec["task_id"], spec["is_current"]) == (
        spec_id,
        task["task_id"],
        True,
    )
    # Created from the same text the draft was generated from.
    assert spec["stale"] is False
    assert task["spec_complexity"] == "M"
    assert "task.spec_attach" in audit_actions(on)


def _other_creator(settings: Settings, spec_id: str) -> None:
    fetch(
        settings,
        "UPDATE task_specs SET created_by_kind = 'orchestrator', created_by_id = 'chat' "
        "WHERE spec_id = :id RETURNING 1",
        id=spec_id,
    )


def _expired(settings: Settings, spec_id: str) -> None:
    fetch(
        settings,
        "UPDATE task_specs SET created_at = now() - interval '8 days' WHERE spec_id = :id "
        "RETURNING 1",
        id=spec_id,
    )


@pytest.mark.parametrize(
    "case", ["other-project", "other-creator", "not-done", "expired", "attached-already"]
)
def test_a_draft_that_may_not_be_attached_refuses_the_task(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    answering(monkeypatch)
    add_project(on, "p2", "other")
    spec_id = draft(panel)["spec_id"]
    if case != "not-done":
        run_job(on, spec_id)
    project = "p2" if case == "other-project" else PROJECT
    if case == "other-creator":
        _other_creator(on, spec_id)
    if case == "expired":
        _expired(on, spec_id)
    if case == "attached-already":
        create_task(panel, spec_id=spec_id)
    tasks_before = len(fetch(on, "SELECT task_id FROM tasks"))

    response = panel.post("/api/tasks", json={**DRAFT, "project_id": project, "spec_id": spec_id})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "spec_not_attachable"
    assert len(fetch(on, "SELECT task_id FROM tasks")) == tasks_before


def test_an_unknown_draft_refuses_the_task(panel: TestClient) -> None:
    response = panel.post("/api/tasks", json={**DRAFT, "spec_id": "nope"})

    assert response.status_code == 404


def test_the_owner_edits_a_draft_before_the_task_exists(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(monkeypatch)
    spec_id = draft(panel)["spec_id"]
    run_job(on, spec_id)

    edited = panel.put(f"/api/task-specs/{spec_id}", json=edit_body(complexity="S"))
    task = create_task(panel, spec_id=spec_id)

    assert edited.status_code == 200
    assert (task["spec"]["state"], task["spec"]["complexity"]) == ("edited", "S")


# --- the board ----------------------------------------------------------------------------


def _count_statements(client: TestClient, path: str) -> int:
    engine = client.app.state.engine.sync_engine  # type: ignore[attr-defined]
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(path).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(seen)


def test_the_board_costs_the_same_with_one_spec_or_five(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated_task(panel, on, monkeypatch)
    one = _count_statements(panel, "/api/tasks")

    for _ in range(4):
        generated_task(panel, on, monkeypatch)
    five = _count_statements(panel, "/api/tasks")

    cards = panel.get("/api/tasks").json()
    assert [card["spec_complexity"] for card in cards] == ["M"] * 5
    assert five == one
