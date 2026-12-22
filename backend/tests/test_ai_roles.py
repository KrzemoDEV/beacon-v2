"""Settings -> AI: a model per role, custom roles, the orchestrator."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import PASSWORD

URL = "/api/settings/ai-roles"
REMOTE = "vendor/remote-model"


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
        "adr_writer",
        "reviewer",
        "embedder",
    }
    assert found["orchestrator"]["orchestrator"] is True
    assert found["orchestrator"]["effective_model"] == "test-orchestrator"
    assert found["summarizer"]["effective_model"] == "test-fast"
    assert found["adr_writer"]["effective_model"] == "test-orchestrator"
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


@pytest.fixture
def review_on(ai_settings: Settings) -> Iterator[TestClient]:
    """The review endpoint with two models (BEACON_REVIEW_AI_MODEL, BEACON_REVIEW_AI_MODELS)."""
    on = ai_settings.model_copy(
        update={
            "review_ai_base_url": "http://review.test/v1",
            "review_ai_model": "review-small",
            "review_ai_models": "review-big, review-small",
        }
    )
    with TestClient(create_app(on)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


def test_the_reviewer_picks_one_of_the_review_endpoints_models(review_on: TestClient) -> None:
    reviewer = _by_id(review_on.get(URL).json())["reviewer"]
    assert reviewer["models"] == ["review-small", "review-big"]
    assert reviewer["effective_model"] == "review-small"
    body = review_on.patch(f"{URL}/reviewer", json={"model": "review-big"}).json()
    assert _by_id(body)["reviewer"]["effective_model"] == "review-big"
    # A chat model is not on the review endpoint, nor is a made-up name.
    assert review_on.patch(f"{URL}/reviewer", json={"model": "test-strong"}).status_code == 422
    assert review_on.patch(f"{URL}/reviewer", json={"model": "nope"}).status_code == 422


def test_the_reviewer_offers_nothing_while_the_review_model_is_off(
    ai_client_app: TestClient,
) -> None:
    reviewer = _by_id(ai_client_app.get(URL).json())["reviewer"]
    assert (reviewer["models"], reviewer["effective_model"]) == ([], None)
    assert ai_client_app.patch(f"{URL}/reviewer", json={"model": "review-big"}).status_code == 422


def test_the_reviewer_cannot_be_the_orchestrator(review_on: TestClient) -> None:
    found = _by_id(review_on.get(URL).json())
    assert found["reviewer"]["can_orchestrate"] is False
    assert found["embedder"]["can_orchestrate"] is False
    assert found["summarizer"]["can_orchestrate"] is True
    assert review_on.patch(f"{URL}/reviewer", json={"orchestrator": True}).status_code == 409
    assert _by_id(review_on.get(URL).json())["orchestrator"]["orchestrator"] is True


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


@pytest.fixture
def chat_only_remote(ai_settings: Settings) -> Iterator[TestClient]:
    """OpenRouter allowed for the chat only (BEACON_OPENROUTER_PURPOSES=beacon.chat)."""
    remote = ai_settings.model_copy(
        update={
            "openrouter_api_key": SecretStr("sk-or-test"),
            "openrouter_models": REMOTE,
            "openrouter_purposes": "beacon.chat",
        }
    )
    with TestClient(create_app(remote)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


def test_a_remote_chat_model_is_not_inherited_or_offered_for_specs(
    chat_only_remote: TestClient,
) -> None:
    client = chat_only_remote
    made = _by_id(client.patch(f"{URL}/orchestrator", json={"model": REMOTE}).json())
    assert made["orchestrator"]["effective_model"] == REMOTE
    assert REMOTE in made["orchestrator"]["models"]
    # The spec generator inherits the chat's model only where specs may go.
    assert made["spec_generator"]["effective_model"] == "test-orchestrator"
    assert REMOTE not in made["spec_generator"]["models"]
    assert client.patch(f"{URL}/spec_generator", json={"model": REMOTE}).status_code == 422
    status = client.get("/api/ai/status").json()
    assert status["spec_model"] == "test-orchestrator"
    assert REMOTE in status["models"]
    assert REMOTE not in status["spec_models"]


def test_a_remote_chat_model_is_not_offered_for_adrs(chat_only_remote: TestClient) -> None:
    client = chat_only_remote
    made = _by_id(client.patch(f"{URL}/orchestrator", json={"model": REMOTE}).json())
    assert made["adr_writer"]["effective_model"] == "test-orchestrator"
    assert REMOTE not in made["adr_writer"]["models"]
    refused = client.patch(f"{URL}/adr_writer", json={"model": REMOTE})
    assert refused.status_code == 422
    assert REMOTE in refused.json()["detail"]
