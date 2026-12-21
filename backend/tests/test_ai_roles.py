"""Settings -> AI: a model per role, custom roles, the orchestrator."""

from fastapi.testclient import TestClient

URL = "/api/settings/ai-roles"


def _by_id(body: dict) -> dict:  # type: ignore[type-arg]
    return {r["role_id"]: r for r in body["roles"]}


def test_builtin_roles_are_seeded(ai_client_app: TestClient) -> None:
    body = ai_client_app.get(URL).json()
    found = _by_id(body)
    assert set(found) == {
        "orchestrator",
        "summarizer",
        "alerter",
        "spec_generator",
        "reviewer",
        "embedder",
    }
    assert found["orchestrator"]["orchestrator"] is True
    assert found["orchestrator"]["effective_model"] == "test-orchestrator"
    assert found["summarizer"]["effective_model"] == "test-fast"
    assert body["models"] == ["test-orchestrator", "test-strong"]


def test_a_role_model_must_be_offered_and_can_be_reset(ai_client_app: TestClient) -> None:
    bad = ai_client_app.patch(f"{URL}/summarizer", json={"model": "nope"})
    assert bad.status_code == 422
    ok = ai_client_app.patch(f"{URL}/summarizer", json={"model": "test-strong"})
    assert _by_id(ok.json())["summarizer"]["effective_model"] == "test-strong"
    reset = ai_client_app.patch(f"{URL}/summarizer", json={"model": None})
    assert _by_id(reset.json())["summarizer"]["model"] is None
    assert _by_id(reset.json())["summarizer"]["effective_model"] == "test-fast"


def test_custom_role_can_become_the_chat_orchestrator(ai_client_app: TestClient) -> None:
    created = ai_client_app.post(
        URL, json={"role_id": "planner", "label": "Planner", "model": "test-strong"}
    )
    assert created.status_code == 201
    assert ai_client_app.post(URL, json={"role_id": "planner", "label": "x"}).status_code == 409
    assert ai_client_app.post(URL, json={"role_id": "Bad Id", "label": "x"}).status_code == 422
    made = ai_client_app.patch(f"{URL}/planner", json={"orchestrator": True})
    found = _by_id(made.json())
    assert found["planner"]["orchestrator"] is True
    assert found["orchestrator"]["orchestrator"] is False
    # The chat's default model follows the orchestrator role.
    assert ai_client_app.get("/api/ai/status").json()["default_model"] == "test-strong"
    # Roles without a choice inherit the orchestrator's model.
    assert found["spec_generator"]["effective_model"] == "test-strong"


def test_the_orchestrator_cannot_be_unset_or_deleted_and_builtins_stay(
    ai_client_app: TestClient,
) -> None:
    assert (
        ai_client_app.patch(f"{URL}/orchestrator", json={"orchestrator": False}).status_code == 409
    )
    assert ai_client_app.delete(f"{URL}/orchestrator").status_code == 409
    assert ai_client_app.delete(f"{URL}/reviewer").status_code == 409
    assert ai_client_app.patch(f"{URL}/reviewer", json={"label": "x"}).status_code == 409
    ai_client_app.post(URL, json={"role_id": "tmp", "label": "Tmp"})
    assert ai_client_app.delete(f"{URL}/tmp").status_code == 204
    assert ai_client_app.delete(f"{URL}/tmp").status_code == 404


def test_the_reviewer_may_name_a_model_of_the_review_endpoint(ai_client_app: TestClient) -> None:
    body = ai_client_app.patch(f"{URL}/reviewer", json={"model": "review-big"}).json()
    assert _by_id(body)["reviewer"]["effective_model"] == "review-big"


def test_needs_login(client: TestClient) -> None:
    assert client.get(URL).status_code == 401


def test_embedder_is_shown_but_fixed_and_alerter_is_a_role(ai_client_app: TestClient) -> None:
    found = _by_id(ai_client_app.get(URL).json())
    assert found["embedder"]["fixed"] is True
    assert found["embedder"]["effective_model"] == "test-embed"
    assert found["alerter"]["effective_model"] == "test-fast"
    assert ai_client_app.patch(f"{URL}/embedder", json={"model": "test-strong"}).status_code == 409
    assert ai_client_app.patch(f"{URL}/embedder", json={"orchestrator": True}).status_code == 409


def test_status_offers_the_spec_generator_model(ai_client_app: TestClient) -> None:
    ai_client_app.patch(f"{URL}/spec_generator", json={"model": "test-strong"})
    assert ai_client_app.get("/api/ai/status").json()["spec_model"] == "test-strong"
