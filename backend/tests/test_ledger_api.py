"""The ledger REST API: the session principal, scope, visibility, idempotency."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import auth_for, make_event, post_event, unlink_session
from tests.ledger_helpers import REMOTE, body, login, logout, s_headers, world

URL = "/api/projects/demo/ledger/entries"


def test_append_then_retry_then_secret(client: TestClient) -> None:
    token = world(client)
    item = body(summary="The cache key ignores the locale")
    first = client.post(URL, json=item, headers=s_headers(token))
    assert first.status_code == 201, first.text
    stored = first.json()
    assert (stored["seq"], stored["duplicate"]) == (1, False)
    assert stored["provenance"]["actor_kind"] == "session"
    assert stored["provenance"]["agent"] == "claude-code"
    assert stored["provenance"]["machine"] == "mac-mini"
    assert stored["source"].endswith("/sessions/s-1")

    again = client.post(URL, json=item, headers=s_headers(token))
    assert again.status_code == 200
    assert (again.json()["seq"], again.json()["duplicate"]) == (1, True)

    leaked = client.post(URL, json=body(summary="use ghp_" + "x1" * 20), headers=s_headers(token))
    assert leaked.status_code == 422
    assert leaked.json()["code"] == "secret_detected"
    assert "github-token" in leaked.json()["detail"]
    assert client.post(URL, json=body(), headers=s_headers(token)).json()["seq"] == 2


def test_who_may_call(client: TestClient) -> None:
    token = world(client)
    # No credential, a machine without a session, an unknown session.
    assert client.post(URL, json=body()).status_code == 401
    assert (
        client.post(URL, json=body(), headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )
    assert client.post(URL, json=body(), headers=s_headers(token, "nope")).status_code == 401
    # A v1 HMAC ingest token opens nothing here.
    event = make_event(session_id="s-1")
    hmac_headers = {**auth_for(event), "X-Beacon-Session": "s-1"}
    assert client.post(URL, json=body(), headers=hmac_headers).status_code == 401
    # The session id as a query parameter works like the header.
    ok = client.post(
        f"{URL}?session_id=s-1", json=body(), headers={"Authorization": f"Bearer {token}"}
    )
    assert ok.status_code == 201
    mismatch = client.post(f"{URL}?session_id=s-2", json=body(), headers=s_headers(token))
    assert mismatch.status_code == 400


def test_a_session_uses_only_its_own_project(client: TestClient, settings: Settings) -> None:
    token = world(client)
    login(client)
    client.post("/api/projects", json={"slug": "other", "name": "Other"})
    logout(client)
    response = client.post(
        "/api/projects/other/ledger/entries", json=body(), headers=s_headers(token)
    )
    assert response.status_code == 403
    assert (
        client.get("/api/projects/other/ledger/entries", headers=s_headers(token)).status_code
        == 403
    )

    # A session in no project can do nothing.
    post_event(client, session_id="s-lost")
    unlink_session(settings, "s-lost")
    lost = client.post("/api/ledger/entries", json=body(), headers=s_headers(token, "s-lost"))
    assert lost.status_code == 403
    # The project-less routes use the session's own project.
    own = client.post("/api/ledger/entries", json=body(), headers=s_headers(token))
    assert own.status_code == 201 and own.json()["project"] == "demo"


def test_private_entries_are_hidden_from_every_session(client: TestClient) -> None:
    token = world(client)
    client.post(URL, json=body(summary="shared note"), headers=s_headers(token))
    secret = body(summary="private note", visibility="private")
    client.post(URL, json=secret, headers=s_headers(token))
    decision = body(
        type="decision", subject="db/hidden", status="proposed", summary="private plan",
        visibility="private",
    )  # fmt: skip
    client.post(URL, json=decision, headers=s_headers(token))

    tail = client.get(URL, headers=s_headers(token)).json()
    one = client.get(f"{URL}/{secret['id']}", headers=s_headers(token))
    current = client.get("/api/projects/demo/ledger/current", headers=s_headers(token)).json()
    found = client.get("/api/ledger/search?q=private", headers=s_headers(token)).json()
    # An old client still asking for the wide audience gets the same answer.
    asking = client.get(f"{URL}?audience=lan", headers=s_headers(token)).json()

    assert [e["summary"] for e in tail] == ["shared note"]
    assert one.status_code == 404
    assert current == []
    assert found == []
    assert asking == tail
    login(client)
    assert len(client.get(URL).json()) == 3  # the panel sees everything
    assert client.get(f"{URL}/{secret['id']}").status_code == 200


@pytest.mark.parametrize("path", ["/api/ledger/digest", "/api/ledger/entries"])
def test_the_shared_hmac_secret_cannot_act_as_a_session_on_the_ledger(
    client: TestClient, path: str
) -> None:
    # A v1 (HMAC) token has no machine row behind it, so it cannot even act as
    # a session on the ledger API. (It reports under a name never enrolled:
    # an enrolled one is refused on ingest already.)
    world(client)
    event = make_event(machine="v1-box", session_id="s-hmac", tool="local-llm", git_remote=REMOTE)
    assert client.post("/events", json=event, headers=auth_for(event)).status_code == 204
    response = client.get(path, headers={**auth_for(event), "X-Beacon-Session": "s-hmac"})
    assert response.status_code == 401


def test_get_current_search_and_types(client: TestClient) -> None:
    token = world(client)
    decision = client.post(
        URL,
        json=body(
            type="decision",
            subject="api/auth/token-ttl",
            status="accepted",
            summary="Cut the access-token TTL to 15 minutes",
            body=[{"kind": "text", "text": "Clock skew let revoked tokens live for an hour."}],
        ),
        headers=s_headers(token),
    ).json()
    assert decision["status"] == "proposed"
    client.post(
        URL, json=body(type="question", summary="Who owns the cron job?"), headers=s_headers(token)
    )

    one = client.get(f"{URL}/{decision['id'].lower()}", headers=s_headers(token))
    assert one.status_code == 200 and one.json()["body"][0]["text"].startswith("Clock skew")
    assert (
        client.get(f"{URL}/01ARZ3NDEKTSV4RRFFQ69G5FAV", headers=s_headers(token)).status_code == 404
    )

    current = client.get("/api/projects/demo/ledger/current", headers=s_headers(token)).json()
    assert current[0]["subject"] == "api/auth/token-ttl"
    assert current[0]["pending"]["id"] == decision["id"] and current[0]["accepted"] is None

    found = client.get(
        "/api/projects/demo/ledger/search?q=revoked", headers=s_headers(token)
    ).json()
    assert [e["id"] for e in found] == [decision["id"]]
    assert (
        client.get("/api/ledger/search?q=cron", headers=s_headers(token)).json()[0]["type"]
        == "question"
    )

    questions = client.get(f"{URL}?types=question", headers=s_headers(token)).json()
    assert [e["type"] for e in questions] == ["question"]
    assert client.get(f"{URL}?types=nonsense", headers=s_headers(token)).status_code == 400
    newest = client.get(f"{URL}?order=desc&limit=1", headers=s_headers(token)).json()
    assert newest[0]["type"] == "question"


def test_status_entries_are_in_the_tail(client: TestClient) -> None:
    token = world(client)
    client.post(URL, json=body(), headers=s_headers(token))
    client.post(URL, json=body(type="status", summary="running tests"), headers=s_headers(token))
    tail = client.get(URL, headers=s_headers(token)).json()
    assert [(e["seq"], e["type"]) for e in tail] == [(1, "finding"), (2, "status")]
    assert tail[1]["expires_at"] is not None
    assert client.get(f"{URL}?after_seq=1", headers=s_headers(token)).json()[0]["seq"] == 2


def test_archived_projects_are_read_only(client: TestClient) -> None:
    token = world(client)
    login(client)
    client.post("/api/projects/demo/archive")
    logout(client)
    refused = client.post(URL, json=body(), headers=s_headers(token))
    assert refused.status_code == 409
    assert refused.json()["code"] == "project_archived"
    assert client.get(URL, headers=s_headers(token)).status_code == 200


@pytest.fixture
def limited_client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings.model_copy(update={"ledger_append_per_min": 2}))) as c:
        yield c


def test_appends_are_rate_limited(limited_client: TestClient) -> None:
    token = world(limited_client)
    for _ in range(2):
        assert limited_client.post(URL, json=body(), headers=s_headers(token)).status_code == 201
    assert limited_client.post(URL, json=body(), headers=s_headers(token)).status_code == 429
