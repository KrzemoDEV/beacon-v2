"""Phoenix settings, the client and GET /api/llm/* (against the fake server)."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from beacon.config import Settings
from beacon.llm import phoenix as phoenix_module
from beacon.llm import summary as summary_module
from beacon.llm.phoenix import PhoenixClient
from beacon.llm.spans import MAX_MESSAGE_CHARS
from beacon.main import create_app
from beacon.secret_scan import WITHHELD
from tests.conftest import PASSWORD
from tests.fakes.fake_phoenix import (
    LIST_PAGE,
    PROJECT_ID,
    FakePhoenix,
    embedding_span,
    llm_span,
    span_id,
    trace_id,
)

KEY = "phx-test-secret-key"
BROWSE = "http://traces.test"
GENERIC_FAILURE = {"detail": "the tracing server did not answer"}

OpenApp = Callable[..., AbstractContextManager[TestClient]]


@pytest.fixture
def phoenix_settings(settings: Settings) -> Settings:
    """``settings`` with the Phoenix link configured (a fake is wired in below)."""
    return settings.model_copy(
        update={
            "phoenix_url": "http://phoenix.test",
            "phoenix_api_key": SecretStr(KEY),
            "phoenix_browse_url": BROWSE,
        }
    )


@pytest.fixture
def fake() -> FakePhoenix:
    return FakePhoenix(spans=[llm_span(n) for n in (3, 2, 1)], key=KEY)


@pytest.fixture
def open_app(phoenix_settings: Settings, fake: FakePhoenix) -> OpenApp:
    """``with open_app(browse_url=None) as c:`` is a logged-in client of an app
    whose Phoenix link goes to ``fake``; keyword arguments change settings."""

    @contextmanager
    def opened(**changes: Any) -> Iterator[TestClient]:
        settings = phoenix_settings.model_copy(update=changes)
        app = create_app(settings)
        # The client is built in create_app; swap it for one wired to the fake.
        app.state.phoenix = PhoenixClient(settings, transport=fake.transport())
        with TestClient(app) as c:
            assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
            yield c

    return opened


@pytest.fixture
def llm(open_app: OpenApp) -> Iterator[TestClient]:
    with open_app() as c:
        yield c


# --- off, and who may ask -----------------------------------------------------------


def test_off_status_is_200_and_asks_nobody(user_client: TestClient) -> None:
    response = user_client.get("/api/llm/status")

    assert response.status_code == 200
    assert response.json() == {
        "configured": False,
        "reachable": None,
        "detail": None,
        "project": None,
        "browse_url": None,
        "checked_at": None,
    }


@pytest.mark.parametrize(
    "path", ["/api/llm/calls", f"/api/llm/calls/{span_id(1)}", "/api/llm/summary"]
)
def test_off_calls_are_a_409_that_names_the_setting(user_client: TestClient, path: str) -> None:
    response = user_client.get(path)

    assert response.status_code == 409
    assert "BEACON_PHOENIX_URL" in response.json()["detail"]


@pytest.mark.parametrize(
    "path",
    ["/api/llm/status", "/api/llm/calls", f"/api/llm/calls/{span_id(1)}", "/api/llm/summary"],
)
def test_the_routes_need_a_login(
    client: TestClient, fake: FakePhoenix, path: str, phoenix_settings: Settings
) -> None:
    assert client.get(path).status_code == 401

    # Also with the link configured: a refusal, and nothing asked of Phoenix.
    app = create_app(phoenix_settings)
    app.state.phoenix = PhoenixClient(phoenix_settings, transport=fake.transport())
    with TestClient(app) as anonymous:
        assert anonymous.get(path).status_code == 401
    assert fake.requests == []


# --- settings -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "variable"),
    [("phoenix_url", "BEACON_PHOENIX_URL"), ("phoenix_browse_url", "BEACON_PHOENIX_BROWSE_URL")],
)
@pytest.mark.parametrize("value", ["ftp://phoenix", "phoenix:6006", "file:///tmp/x", "//phoenix"])
def test_an_address_that_is_not_http_is_refused_at_start(
    field: str, variable: str, value: str
) -> None:
    with pytest.raises(ValidationError, match=variable):
        Settings(**{field: value})


def test_blank_addresses_are_off_and_a_trailing_slash_is_dropped() -> None:
    off = Settings(phoenix_url="  ", phoenix_browse_url="")
    on = Settings(phoenix_url="http://phoenix.test:6006/", phoenix_browse_url=" https://t.test/ ")

    assert (off.phoenix_enabled, off.phoenix_browse_url) == (False, None)
    assert on.phoenix_url == "http://phoenix.test:6006"
    assert on.phoenix_browse_url == "https://t.test"


def test_the_project_defaults_to_default() -> None:
    assert Settings().phoenix_project == "default"
    assert Settings(phoenix_project="   ").phoenix_project == "default"
    assert Settings(phoenix_project="litellm").phoenix_project == "litellm"


def test_a_project_name_with_a_slash_is_refused_at_start() -> None:
    with pytest.raises(ValidationError, match="BEACON_PHOENIX_PROJECT"):
        Settings(phoenix_project="team/calls")


def test_a_blank_key_is_none_and_a_real_one_stays_out_of_reprs() -> None:
    assert Settings(phoenix_api_key=SecretStr("  ")).phoenix_api_key is None
    settings = Settings(phoenix_url="http://phoenix.test", phoenix_api_key=SecretStr(KEY))

    assert KEY not in repr(settings)
    assert KEY not in str(settings.model_dump())


# --- status ---------------------------------------------------------------------------


def test_status_of_a_reachable_server(llm: TestClient, fake: FakePhoenix) -> None:
    before = datetime.now(UTC)
    response = llm.get("/api/llm/status")

    body = response.json()
    checked_at = datetime.fromisoformat(body.pop("checked_at"))
    assert body == {
        "configured": True,
        "reachable": True,
        "detail": None,
        "project": "default",
        "browse_url": BROWSE,
    }
    assert before <= checked_at <= datetime.now(UTC)
    assert KEY not in response.text


def test_status_is_cached(llm: TestClient, fake: FakePhoenix) -> None:
    first = llm.get("/api/llm/status").json()
    fake.failure = "status:500"

    # The cached answer: the panel polls, the server is not hammered.
    second = llm.get("/api/llm/status").json()
    assert second["reachable"] is True
    assert second["checked_at"] == first["checked_at"]
    assert len(fake.requests) == 1


def test_a_fresh_status_asks_the_server_again(
    llm: TestClient, fake: FakePhoenix, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = llm.get("/api/llm/status").json()
    fake.failure = "status:500"
    # The last check is older than the floor (shortened to "any age").
    monkeypatch.setattr(phoenix_module, "FRESH_FLOOR_SECONDS", 0.0)

    second = llm.get("/api/llm/status", params={"fresh": "true"}).json()

    assert second["reachable"] is False
    assert datetime.fromisoformat(second["checked_at"]) > datetime.fromisoformat(
        first["checked_at"]
    )
    assert len(fake.requests) == 2


def test_a_fresh_status_within_two_seconds_of_the_last_check_is_the_cached_one(
    llm: TestClient, fake: FakePhoenix
) -> None:
    first = llm.get("/api/llm/status").json()
    fake.failure = "status:500"

    # "Retry" pressed in a loop does not reach the server more than every 2 s.
    for _ in range(3):
        again = llm.get("/api/llm/status", params={"fresh": "true"}).json()
        assert again == first
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("failure", "words"),
    [
        pytest.param("timeout", "did not answer in time", id="timeout"),
        pytest.param("refused", "cannot connect to the tracing server", id="down"),
        pytest.param("status:500", "HTTP 500", id="server-error"),
        pytest.param("garbage", "not JSON", id="garbage"),
        pytest.param("shape", "not a Phoenix API response", id="wrong-shape"),
    ],
)
def test_status_says_why_the_server_is_not_reachable(
    llm: TestClient, fake: FakePhoenix, failure: str, words: str
) -> None:
    fake.failure = failure

    body = llm.get("/api/llm/status").json()

    assert body["configured"] is True
    assert body["reachable"] is False
    assert words in body["detail"]
    assert "internal detail" not in body["detail"]  # the server's own text


def test_status_says_when_the_key_is_refused(open_app: OpenApp, fake: FakePhoenix) -> None:
    with open_app(phoenix_api_key=SecretStr("another-key")) as c:
        response = c.get("/api/llm/status")

    assert response.json()["reachable"] is False
    assert "refused the API key (HTTP 401)" in response.json()["detail"]
    assert "another-key" not in response.text
    assert KEY not in response.text


def test_status_says_when_the_project_is_not_there_yet(open_app: OpenApp) -> None:
    with open_app(phoenix_project="nothing-yet") as c:
        body = c.get("/api/llm/status").json()

    assert body["reachable"] is True
    assert "'nothing-yet' does not exist" in body["detail"]


def test_a_project_that_does_not_exist_yet_has_no_calls_not_a_failure(open_app: OpenApp) -> None:
    # Phoenix creates the project with its first span and answers 404 until
    # then: the panel shows the status hint and an empty list, not an error.
    with open_app(phoenix_project="nothing-yet") as c:
        listed = c.get("/api/llm/calls")
        detail = c.get(f"/api/llm/calls/{span_id(1)}")

    assert listed.status_code == 200
    assert listed.json() == {"calls": [], "next_cursor": None}
    assert detail.status_code == 404


# --- the list -------------------------------------------------------------------------


def test_the_list_maps_the_spans_newest_first(llm: TestClient, fake: FakePhoenix) -> None:
    response = llm.get("/api/llm/calls")

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] is None
    assert [c["span_id"] for c in body["calls"]] == [span_id(3), span_id(2), span_id(1)]
    assert body["calls"][0] == {
        "span_id": span_id(3),
        "trace_id": trace_id(3),
        "started_at": "2026-01-01T10:00:03.500000Z",
        "duration_ms": 250,
        "model": "orchestrator",
        "upstream_model": "openai/example-model-q4",
        "status": "ok",
        "finish_reason": "stop",
        "prompt_tokens": 23,
        "completion_tokens": 5,
        "total_tokens": 28,
        "cost_usd": None,
        "caller": "192.0.2.7",
        "route": "/v1/chat/completions",
        "content_captured": True,
        "url": f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(3)}",
        # "orchestrator" is not a model of this test's settings (no AI configured).
        "endpoint": None,
    }


def test_the_list_asks_for_newest_first_model_calls_of_the_project(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get("/api/llm/calls")

    (request,) = fake.spans_requests()
    assert request.url.path == "/v1/projects/default/spans"
    # Chat and embeddings in one request: Phoenix matches any repeated kind.
    assert request.url.params.multi_items() == [
        ("limit", "25"),
        ("sort", "start_time"),
        ("order", "desc"),
        ("span_kind", "LLM"),
        ("span_kind", "EMBEDDING"),
    ]


def test_embedding_calls_are_listed_with_the_chat_calls_and_not_the_proxy_spans(
    llm: TestClient, fake: FakePhoenix
) -> None:
    proxy_span = llm_span(5) | {"name": "Received Proxy Server Request", "span_kind": "UNKNOWN"}
    fake.spans = [proxy_span, embedding_span(4, caller="beacon.kb-index"), llm_span(3)]

    calls = llm.get("/api/llm/calls").json()["calls"]

    assert [c["span_id"] for c in calls] == [span_id(4), span_id(3)]
    embedding = calls[0]
    assert (embedding["model"], embedding["route"]) == ("embed-small", "/v1/embeddings")
    assert (embedding["status"], embedding["caller"]) == ("ok", "beacon.kb-index")


def test_the_list_never_carries_prompt_or_answer_text(llm: TestClient) -> None:
    response = llm.get("/api/llm/calls")

    assert "secret question" not in response.text
    assert "secret answer" not in response.text
    assert all("input" not in c and "output" not in c for c in response.json()["calls"])


def test_a_cursor_goes_to_the_server_and_the_next_one_comes_back(
    llm: TestClient, fake: FakePhoenix
) -> None:
    first = llm.get("/api/llm/calls", params={"limit": 2}).json()
    second = llm.get("/api/llm/calls", params={"limit": 2, "cursor": first["next_cursor"]}).json()

    assert [c["span_id"] for c in first["calls"]] == [span_id(3), span_id(2)]
    assert first["next_cursor"] == "2"
    assert [c["span_id"] for c in second["calls"]] == [span_id(1)]
    assert second["next_cursor"] is None
    assert fake.spans_requests()[1].url.params["cursor"] == "2"


def test_a_cursor_the_server_refuses_is_a_422(llm: TestClient) -> None:
    response = llm.get("/api/llm/calls", params={"cursor": "bad"})

    assert response.status_code == 422
    assert response.json() == {"detail": "the cursor is not valid"}


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": -1},
        {"limit": "many"},
        {"cursor": ""},
        {"cursor": "x" * 2049},
    ],
    ids=["zero", "over", "negative", "text", "empty-cursor", "long-cursor"],
)
def test_the_limit_and_cursor_are_bounded(
    llm: TestClient, fake: FakePhoenix, params: dict[str, Any]
) -> None:
    assert llm.get("/api/llm/calls", params=params).status_code == 422
    assert fake.requests == []


def test_the_largest_page_is_allowed(llm: TestClient, fake: FakePhoenix) -> None:
    assert llm.get("/api/llm/calls", params={"limit": 100}).status_code == 200
    assert fake.spans_requests()[0].url.params["limit"] == "100"


def test_an_unreadable_span_is_skipped_not_a_500(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [llm_span(3), "junk", {"context": {}}, llm_span(2, content=False)]

    response = llm.get("/api/llm/calls")

    assert response.status_code == 200
    calls = response.json()["calls"]
    assert [c["span_id"] for c in calls] == [span_id(3), span_id(2)]
    assert calls[1]["content_captured"] is False


# --- links into Phoenix -----------------------------------------------------------------


def test_the_link_is_the_browse_address_the_project_id_and_the_trace(llm: TestClient) -> None:
    url = llm.get("/api/llm/calls").json()["calls"][0]["url"]

    assert url == f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(3)}"


def test_without_a_browse_address_there_is_no_link_and_no_project_lookup(
    open_app: OpenApp, fake: FakePhoenix
) -> None:
    with open_app(phoenix_browse_url=None) as c:
        calls = c.get("/api/llm/calls").json()["calls"]

    assert [call["url"] for call in calls] == [None, None, None]
    assert [r.url.path for r in fake.requests] == ["/v1/projects/default/spans"]


def test_a_browse_address_ending_in_a_slash_does_not_double_it(open_app: OpenApp) -> None:
    # model_copy skips the settings validator, so the client itself must cope.
    with open_app(phoenix_browse_url=f"{BROWSE}/") as c:
        url = c.get("/api/llm/calls").json()["calls"][0]["url"]

    assert url == f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(3)}"


def test_the_project_id_is_looked_up_once_for_many_requests(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get("/api/llm/calls")
    llm.get("/api/llm/calls")

    assert [r.url.path for r in fake.requests].count("/v1/projects/default") == 1


def test_a_project_the_server_does_not_have_gives_no_link(
    llm: TestClient, fake: FakePhoenix
) -> None:
    fake.projects = [{"id": "other", "name": "other"}]

    assert llm.get("/api/llm/calls").json()["calls"][0]["url"] is None


def test_the_project_is_asked_for_by_name_and_the_list_is_never_read(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get("/api/llm/status")
    llm.get("/api/llm/calls")
    llm.get(f"/api/llm/calls/{span_id(2)}")

    paths = {r.url.path for r in fake.requests}
    assert "/v1/projects/default" in paths
    assert "/v1/projects" not in paths
    lookup = next(r for r in fake.requests if r.url.path == "/v1/projects/default")
    assert lookup.headers["authorization"] == f"Bearer {KEY}"


def test_a_project_beyond_the_first_page_of_the_server_is_still_found(
    llm: TestClient, fake: FakePhoenix
) -> None:
    others = [{"id": f"id-{n}", "name": f"project-{n}"} for n in range(LIST_PAGE + 50)]
    fake.projects = [
        *others[: LIST_PAGE + 20],
        {"id": PROJECT_ID, "name": "default"},
        *others[-30:],
    ]
    assert {"id": PROJECT_ID, "name": "default"} not in fake.projects[:LIST_PAGE]

    status = llm.get("/api/llm/status").json()
    url = llm.get("/api/llm/calls").json()["calls"][0]["url"]

    assert status["detail"] is None
    assert url == f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(3)}"


def test_a_project_lookup_that_fails_costs_the_links_not_the_list(
    llm: TestClient, fake: FakePhoenix
) -> None:
    fake.project_failure = "status:500"

    first = llm.get("/api/llm/calls")
    fake.project_failure = None
    second = llm.get("/api/llm/calls")

    assert first.status_code == 200
    assert [call["url"] for call in first.json()["calls"]] == [None, None, None]
    # The failure was not remembered: the next request asks again.
    assert (
        second.json()["calls"][0]["url"] == f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(3)}"
    )


def test_an_answer_that_is_not_a_project_is_not_a_phoenix_api_response(
    phoenix_settings: Settings,
) -> None:
    # What the old list route answers: a list, not the one project asked for.
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json={"data": []}))
    app = create_app(phoenix_settings)
    app.state.phoenix = PhoenixClient(phoenix_settings, transport=transport)
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        body = c.get("/api/llm/status").json()

    assert body["reachable"] is False
    assert "not a Phoenix API response" in body["detail"]


def test_a_server_that_answers_404_everywhere_is_not_a_phoenix_without_the_project(
    phoenix_settings: Settings,
) -> None:
    # A wrong address (some other web server) answers 404 for the project too.
    # Only a server that also answers the project list is a Phoenix without it.
    transport = httpx2.MockTransport(lambda request: httpx2.Response(404, text="Not Found"))
    app = create_app(phoenix_settings)
    app.state.phoenix = PhoenixClient(phoenix_settings, transport=transport)
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        body = c.get("/api/llm/status").json()

    assert body["reachable"] is False
    assert "HTTP 404" in body["detail"]


def test_a_project_id_is_escaped_in_the_link(llm: TestClient, fake: FakePhoenix) -> None:
    fake.projects = [{"id": "a/b?c#d", "name": "default"}]

    url = llm.get("/api/llm/calls").json()["calls"][0]["url"]

    assert url == f"{BROWSE}/projects/a%2Fb%3Fc%23d/traces/{trace_id(3)}"


# --- the detail -----------------------------------------------------------------------


def test_the_detail_has_the_call_and_its_messages(llm: TestClient) -> None:
    response = llm.get(f"/api/llm/calls/{span_id(2)}")

    assert response.status_code == 200
    body = response.json()
    assert body["span_id"] == span_id(2)
    assert body["total_tokens"] == 27
    assert body["content_captured"] is True
    assert body["url"] == f"{BROWSE}/projects/{PROJECT_ID}/traces/{trace_id(2)}"
    assert body["input"] == [{"role": "user", "text": "secret question 2", "truncated": False}]
    assert body["output"] == [{"role": "assistant", "text": "secret answer 2", "truncated": False}]


def test_a_long_message_is_clipped_and_says_so(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [
        llm_span(
            4,
            content=False,
            extra={
                "llm.input_messages.0.message.role": "user",
                "llm.input_messages.0.message.content": "x" * (MAX_MESSAGE_CHARS + 1),
                "llm.input_messages.1.message.role": "user",
                "llm.input_messages.1.message.content": "y" * MAX_MESSAGE_CHARS,
            },
        )
    ]

    first, second = llm.get(f"/api/llm/calls/{span_id(4)}").json()["input"]

    assert len(first["text"]) == MAX_MESSAGE_CHARS
    assert first["truncated"] is True
    assert len(second["text"]) == MAX_MESSAGE_CHARS
    assert second["truncated"] is False


def test_tool_calls_are_rendered_as_readable_lines(llm: TestClient, fake: FakePhoenix) -> None:
    prefix = "llm.output_messages.0.message."
    fake.spans = [
        llm_span(
            5,
            content=False,
            extra={
                prefix + "role": "assistant",
                prefix + "tool_calls.0.tool_call.function.name": "list_sessions",
                prefix + "tool_calls.0.tool_call.function.arguments": '{"limit": 3}',
            },
        )
    ]

    output = llm.get(f"/api/llm/calls/{span_id(5)}").json()["output"]

    assert output == [
        {"role": "assistant", "text": 'list_sessions({"limit": 3})', "truncated": False}
    ]


def test_a_call_without_recorded_content_says_so(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [llm_span(6, content=False)]

    body = llm.get(f"/api/llm/calls/{span_id(6)}").json()

    assert body["content_captured"] is False
    assert body["input"] == []
    assert body["output"] == []


def test_an_unknown_span_is_a_404(llm: TestClient) -> None:
    response = llm.get(f"/api/llm/calls/{span_id(99)}")

    assert response.status_code == 404


def test_a_span_the_server_returns_for_another_id_is_not_taken_for_this_one(
    llm: TestClient, fake: FakePhoenix
) -> None:
    # A server that ignored the span_id filter must not make us show a stranger.
    fake.spans = [llm_span(1)]
    fake.ignores_span_filter = True

    assert llm.get(f"/api/llm/calls/{span_id(99)}").status_code == 404


@pytest.mark.parametrize(
    "span",
    [
        "abc",
        "A03277C9F9CFBE67",
        "a03277c9f9cfbe6",
        "a03277c9f9cfbe677",
        "g03277c9f9cfbe67",
        "%2e%2e",
        "a03277c9f9cfbe67%0a",
        "a03277c9f9cfbe67%3Fx=1",
    ],
    ids=["short", "upper-case", "15", "17", "not-hex", "dots", "newline", "query"],
)
def test_a_span_id_that_is_not_16_hex_digits_never_reaches_the_server(
    llm: TestClient, fake: FakePhoenix, span: str
) -> None:
    assert llm.get(f"/api/llm/calls/{span}").status_code == 422
    assert fake.requests == []


@pytest.mark.parametrize("span", ["..%2Fv1%2Fprojects", "a/b", "../v1/projects"])
def test_a_span_id_with_slashes_matches_no_route_and_reaches_nothing(
    llm: TestClient, fake: FakePhoenix, span: str
) -> None:
    assert llm.get(f"/api/llm/calls/{span}").status_code == 404
    assert fake.requests == []


def test_a_valid_span_id_reaches_the_server_as_a_query_value_only(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get(f"/api/llm/calls/{span_id(2)}")

    (request,) = fake.spans_requests()
    assert request.url.path == "/v1/projects/default/spans"
    assert request.url.params["span_id"] == span_id(2)
    assert set(request.url.params.keys()) == {"span_id", "limit"}


@pytest.mark.parametrize(
    ("project", "path"),
    [
        pytest.param("a?b c#d%e", b"/v1/projects/a%3Fb%20c%23d%25e/spans", id="reserved"),
        # The HTTP client resolves "." and ".." segments: escaped dots stay a name.
        pytest.param("..", b"/v1/projects/%2E%2E/spans", id="dot-dot"),
    ],
)
def test_the_project_name_is_escaped_in_the_upstream_path(
    open_app: OpenApp, fake: FakePhoenix, project: str, path: bytes
) -> None:
    with open_app(phoenix_project=project) as c:
        # The fake has no such project: no calls, the same as a real Phoenix.
        assert c.get("/api/llm/calls").json() == {"calls": [], "next_cursor": None}

    (request,) = fake.spans_requests()
    assert request.url.raw_path.startswith(path)


# --- secrets in the text ----------------------------------------------------------------

# Synthetic values built from repeated characters: nothing here is a real credential.
API_KEY = "sk-" + "x" * 30
PASSWORD_VALUE = "hunter2" * 3
BEARER = "Bearer " + "b2" * 15
GITHUB_TOKEN = "ghp_" + "a1" * 20
SECRETS = (API_KEY, PASSWORD_VALUE, BEARER, GITHUB_TOKEN)


def _message(side: str, text: str, role: str = "user") -> dict[str, str]:
    prefix = f"llm.{side}_messages.0.message."
    return {prefix + "role": role, prefix + "content": text}


def test_a_secret_in_a_prompt_is_masked_and_the_rest_is_kept(
    llm: TestClient, fake: FakePhoenix
) -> None:
    fake.spans = [llm_span(4, content=False, extra=_message("input", f"log in with {API_KEY} now"))]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    assert response.json()["input"] == [
        {"role": "user", "text": f"log in with {WITHHELD} now", "truncated": False}
    ]
    assert API_KEY not in response.text


def test_a_secret_in_a_tool_call_argument_is_masked(llm: TestClient, fake: FakePhoenix) -> None:
    prefix = "llm.output_messages.0.message."
    arguments = f'{{"user": "ann", "password": "{PASSWORD_VALUE}"}}'
    fake.spans = [
        llm_span(
            4,
            content=False,
            extra={
                prefix + "role": "assistant",
                prefix + "tool_calls.0.tool_call.function.name": "login",
                prefix + "tool_calls.0.tool_call.function.arguments": arguments,
            },
        )
    ]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    (message,) = response.json()["output"]
    assert message["text"].startswith('login({"user": "ann", ')
    assert WITHHELD in message["text"]
    assert PASSWORD_VALUE not in response.text


def test_a_secret_in_a_command_inside_tool_arguments_is_masked(
    llm: TestClient, fake: FakePhoenix
) -> None:
    # The arguments are JSON, so the quotes of the command inside them are escaped.
    prefix = "llm.output_messages.0.message."
    arguments = json.dumps({"command": f'PGPASSWORD="{PASSWORD_VALUE}" psql -h db'})
    fake.spans = [
        llm_span(
            4,
            content=False,
            extra={
                prefix + "role": "assistant",
                prefix + "tool_calls.0.tool_call.function.name": "shell",
                prefix + "tool_calls.0.tool_call.function.arguments": arguments,
            },
        )
    ]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    (message,) = response.json()["output"]
    assert message["text"].startswith('shell({"command": "PG')
    assert WITHHELD in message["text"]
    assert PASSWORD_VALUE not in response.text


def test_a_secret_in_a_json_encoded_message_with_arguments_as_an_object_is_masked(
    llm: TestClient, fake: FakePhoenix
) -> None:
    # The other shape the parser reads: a JSON string of OpenAI-style messages,
    # whose tool arguments may be an object instead of a string.
    messages = json.dumps(
        [
            {"role": "user", "content": [{"type": "text", "text": f"token is {GITHUB_TOKEN}"}]},
            {
                "role": "assistant",
                "tool_calls": [
                    {"function": {"name": "call", "arguments": {"api_key": f"{API_KEY}"}}}
                ],
            },
        ]
    )
    fake.spans = [llm_span(4, content=False, extra={"gen_ai.input.messages": messages})]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    user, assistant = response.json()["input"]
    assert user["text"] == f"token is {WITHHELD}"
    assert WITHHELD in assistant["text"]
    assert GITHUB_TOKEN not in response.text
    assert API_KEY not in response.text


def test_a_secret_in_a_completion_is_masked(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [
        llm_span(
            4,
            content=False,
            extra=_message("output", f"Use header Authorization: {BEARER}", "assistant"),
        )
    ]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    assert WITHHELD in response.json()["output"][0]["text"]
    assert BEARER not in response.text


def test_a_secret_in_the_text_of_a_failed_call_is_masked_in_the_detail_and_the_list(
    llm: TestClient, fake: FakePhoenix
) -> None:
    fake.spans = [
        llm_span(
            4,
            content=False,
            status_code="ERROR",
            finish_reason=f"error api_key={PASSWORD_VALUE}",
            extra=_message("output", f"Error 401: bad key {API_KEY}", "assistant")
            | {"metadata.requester_ip_address": f"password={PASSWORD_VALUE}"},
        )
    ]

    detail = llm.get(f"/api/llm/calls/{span_id(4)}")
    listed = llm.get("/api/llm/calls")

    assert detail.json()["status"] == "error"
    assert detail.json()["output"][0]["text"] == f"Error 401: bad key {WITHHELD}"
    assert detail.json()["finish_reason"] == f"error {WITHHELD}"
    assert listed.json()["calls"][0]["caller"] == WITHHELD
    for response in (detail, listed):
        assert API_KEY not in response.text
        assert PASSWORD_VALUE not in response.text


def test_values_that_are_not_strings_do_not_break_the_masking(
    llm: TestClient, fake: FakePhoenix
) -> None:
    prefix = "llm.input_messages.0.message."
    fake.spans = [
        llm_span(
            4,
            content=False,
            extra={
                prefix + "role": "user",
                prefix + "content": 12345,
                "llm.input_messages.1.message.role": "assistant",
                "llm.input_messages.1.message.tool_calls.0.tool_call.function.name": None,
                "llm.input_messages.1.message.tool_calls.0.tool_call.function.arguments": 7,
                "litellm.request.route": ["not", "text"],
                "gen_ai.usage.input_tokens": "many",
            },
        )
    ]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    assert response.status_code == 200
    assert response.json()["route"] is None
    # A message whose values are not text is kept (it has a role), with no text.
    assert [(m["role"], m["text"]) for m in response.json()["input"]] == [
        ("user", ""),
        ("assistant", ""),
    ]


def test_a_huge_value_is_clipped_and_masked_without_trouble(
    llm: TestClient, fake: FakePhoenix
) -> None:
    text = ("word " * 20_000) + API_KEY + " " + ("more " * 20_000)
    fake.spans = [llm_span(4, content=False, extra=_message("input", text))]

    response = llm.get(f"/api/llm/calls/{span_id(4)}")

    (message,) = response.json()["input"]
    assert message["truncated"] is True
    assert len(message["text"]) == MAX_MESSAGE_CHARS


def test_a_secret_cut_by_the_clip_is_withheld_not_left_half_visible(
    llm: TestClient, fake: FakePhoenix
) -> None:
    # The first 8,000 characters end in the start of a key: no rule matches the
    # fragment, but it is the front of a real credential.
    fragment = " ghp_" + "a1" * 13  # a token needs 30 characters after "ghp_"
    text = "a" * (MAX_MESSAGE_CHARS - len(fragment)) + fragment + "a1" * 20
    fake.spans = [llm_span(4, content=False, extra=_message("input", text))]

    (message,) = llm.get(f"/api/llm/calls/{span_id(4)}").json()["input"]

    assert message["truncated"] is True
    assert message["text"].endswith(" " + WITHHELD + "…")
    assert "ghp_" not in message["text"]


def test_a_normal_call_is_returned_exactly_as_phoenix_has_it(llm: TestClient) -> None:
    body = llm.get(f"/api/llm/calls/{span_id(2)}").json()
    listed = llm.get("/api/llm/calls").json()["calls"][1]

    assert body["input"] == [{"role": "user", "text": "secret question 2", "truncated": False}]
    assert (body["model"], body["caller"], body["route"]) == (
        "orchestrator",
        "192.0.2.7",
        "/v1/chat/completions",
    )
    assert (listed["model"], listed["caller"], listed["finish_reason"]) == (
        "orchestrator",
        "192.0.2.7",
        "stop",
    )


# --- the key --------------------------------------------------------------------------


def test_the_key_is_sent_as_a_bearer_header_and_nowhere_else(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get("/api/llm/status")
    llm.get("/api/llm/calls")
    llm.get(f"/api/llm/calls/{span_id(1)}")

    assert fake.requests
    for request in fake.requests:
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert KEY not in str(request.url)


def test_without_a_key_no_authorization_header_is_sent(
    open_app: OpenApp, fake: FakePhoenix
) -> None:
    fake.key = None
    with open_app(phoenix_api_key=None) as c:
        assert c.get("/api/llm/calls").status_code == 200

    assert all("authorization" not in r.headers for r in fake.requests)


# --- failures -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/api/llm/calls", f"/api/llm/calls/{span_id(1)}", "/api/llm/summary"]
)
@pytest.mark.parametrize(
    "failure",
    [
        "status:401",
        "status:500",
        "status:403",
        "status:307",
        "timeout",
        "garbage",
        "shape",
        "oversize",
    ],
)
def test_a_server_that_fails_is_a_502_with_a_generic_detail(
    llm: TestClient,
    fake: FakePhoenix,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    failure: str,
) -> None:
    monkeypatch.setattr(phoenix_module, "MAX_RESPONSE_BYTES", 1_000)
    fake.failure = failure
    caplog.set_level(logging.DEBUG)

    response = llm.get(path)

    assert response.status_code == 502
    assert response.json() == GENERIC_FAILURE
    assert KEY not in response.text
    assert "internal detail" not in response.text
    # The cause is logged (without the key) for the operator.
    assert any(r.name == "beacon.llm.phoenix" for r in caplog.records)
    assert KEY not in caplog.text


def test_a_refused_key_is_a_502_and_never_echoed(
    open_app: OpenApp, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with open_app(phoenix_api_key=SecretStr("another-key")) as c:
        response = c.get("/api/llm/calls")

    assert response.status_code == 502
    assert response.json() == GENERIC_FAILURE
    assert "another-key" not in caplog.text
    assert "another-key" not in response.text


def test_an_address_httpx_cannot_parse_is_unreachable_not_a_500(open_app: OpenApp) -> None:
    # It starts with http://, so the settings accept it; the request cannot be built.
    with open_app(phoenix_url="http://[::1") as c:
        status = c.get("/api/llm/status").json()
        calls = c.get("/api/llm/calls")

    assert status["reachable"] is False
    assert status["detail"] == "the tracing server could not be reached"
    assert calls.status_code == 502
    assert calls.json() == GENERIC_FAILURE


def test_a_server_that_drips_its_answer_is_cut_off_by_the_overall_deadline(
    phoenix_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every byte arrives quickly, so no per-read timeout would ever fire; only
    # the deadline for the whole exchange stops it. The answer does end (after
    # about 10 s, 50 times the deadline), so a missing deadline fails the test
    # instead of hanging it.
    monkeypatch.setattr(phoenix_module, "STATUS_TIMEOUT_SECONDS", 0.2)

    async def drip() -> AsyncIterator[bytes]:
        for _ in range(200):
            await asyncio.sleep(0.05)
            yield b" "

    app = create_app(phoenix_settings)
    app.state.phoenix = PhoenixClient(
        phoenix_settings,
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=drip())),
    )
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        body = c.get("/api/llm/status").json()

    assert body["reachable"] is False
    assert body["detail"] == "the tracing server did not answer in time"


# --- the summary ----------------------------------------------------------------------


def ago(minutes: float) -> str:
    """A span start time ``minutes`` before now (the summary's windows end now)."""
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


def without_counts(span: dict[str, Any]) -> dict[str, Any]:
    for key in list(span["attributes"]):
        if key.startswith("gen_ai.usage."):
            del span["attributes"][key]
    return span


def as_model(model: str) -> dict[str, str]:
    return {"gen_ai.request.model": model}


def test_the_summary_of_an_empty_window_is_all_zeros(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [llm_span(1, start_time=ago(8 * 24 * 60))]  # older than a week

    response = llm.get("/api/llm/summary")

    assert response.status_code == 200
    body = response.json()
    since, until = datetime.fromisoformat(body.pop("since")), datetime.fromisoformat(body["until"])
    assert until - since == timedelta(hours=24)  # the default window
    assert datetime.fromisoformat(body.pop("computed_at")) >= until
    del body["until"]
    assert body == {
        "complete": True,
        "calls": {"total": 0, "ok": 0, "error": 0, "unknown": 0},
        "errors_by_model": [],
        "tokens": {
            "prompt": 0,
            "completion": 0,
            "total": 0,
            "calls_without_counts": 0,
            "largest": None,
        },
        "duration": {"p50_ms": None, "p95_ms": None, "by_model": []},
    }


def test_the_summary_counts_statuses_tokens_and_errors_by_model(
    llm: TestClient, fake: FakePhoenix
) -> None:
    fake.spans = [
        without_counts(llm_span(8, start_time=ago(1))),
        llm_span(6, start_time=ago(2), status_code="ERROR", extra=as_model("reviewer")),
        llm_span(5, start_time=ago(3), finish_reason="length", extra=as_model("reviewer")),
        llm_span(4, start_time=ago(4), finish_reason=None),
        llm_span(3, start_time=ago(5), status_code="ERROR"),
        embedding_span(2, start_time=ago(6)),
        llm_span(1, start_time=ago(7)),
    ]

    body = llm.get("/api/llm/summary").json()

    assert body["complete"] is True
    # The embedding has no finish reason and still counts as ok.
    assert body["calls"] == {"total": 7, "ok": 3, "error": 3, "unknown": 1}
    assert body["errors_by_model"] == [
        {"model": "reviewer", "errors": 2, "calls": 2},
        {"model": "orchestrator", "errors": 1, "calls": 4},
    ]
    assert body["tokens"] == {
        # 26 + 25 + 24 + 23 + 12 (the embedding) + 21
        "prompt": 131,
        "completion": 25,
        "total": 156,
        "calls_without_counts": 1,
        "largest": {"span_id": span_id(6), "total_tokens": 31},
    }
    # Numbers only: no prompt or answer text, as in the list.
    assert "secret question" not in json.dumps(body)
    assert "secret answer" not in json.dumps(body)


def test_the_summary_has_nearest_rank_percentiles_overall_and_per_model(
    llm: TestClient, fake: FakePhoenix
) -> None:
    chats = [llm_span(n, start_time=ago(n), duration_ms=n * 100) for n in range(1, 11)]
    embeddings = [
        embedding_span(20, start_time=ago(20), duration_ms=40),
        embedding_span(21, start_time=ago(21), duration_ms=60),
    ]
    fake.spans = chats + embeddings

    duration = llm.get("/api/llm/summary").json()["duration"]

    # Overall: 40, 60, 100, 200, ..., 1000 (12 values).
    assert (duration["p50_ms"], duration["p95_ms"]) == (400, 1000)
    assert duration["by_model"] == [
        {"model": "orchestrator", "calls": 10, "p50_ms": 500, "p95_ms": 1000},
        {"model": "embed-small", "calls": 2, "p50_ms": 40, "p95_ms": 60},
    ]


def test_the_summary_asks_for_the_model_calls_of_the_window_newest_first(
    llm: TestClient, fake: FakePhoenix
) -> None:
    llm.get("/api/llm/summary", params={"window": "1h"})

    (request,) = fake.spans_requests()
    params = request.url.params
    assert (params["sort"], params["order"]) == ("start_time", "desc")
    assert params.get_list("span_kind") == ["LLM", "EMBEDDING"]
    since = datetime.fromisoformat(params["start_time"])
    assert datetime.fromisoformat(params["end_time"]) - since == timedelta(hours=1)


@pytest.mark.parametrize("window", ["2d", "", "1H"])
def test_only_the_three_windows_are_accepted(llm: TestClient, window: str) -> None:
    assert llm.get("/api/llm/summary", params={"window": window}).status_code == 422


def test_the_summary_stops_at_the_call_cap_and_says_so(
    llm: TestClient, fake: FakePhoenix, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(summary_module, "SUMMARY_MAX_CALLS", 3)
    monkeypatch.setattr(summary_module, "SUMMARY_PAGE_SIZE", 2)
    fake.spans = [llm_span(n, start_time=ago(10 - n)) for n in range(9, 4, -1)]

    body = llm.get("/api/llm/summary").json()

    assert body["complete"] is False
    assert body["calls"]["total"] == 3
    # The newest three: 9, 8 and 7.
    assert body["tokens"]["total"] == (25 + 9) + (25 + 8) + (25 + 7)
    assert len(fake.spans_requests()) == 2  # no page beyond the cap


def test_a_window_with_exactly_the_cap_is_complete(
    llm: TestClient, fake: FakePhoenix, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(summary_module, "SUMMARY_MAX_CALLS", 3)
    monkeypatch.setattr(summary_module, "SUMMARY_PAGE_SIZE", 2)
    fake.spans = [llm_span(n, start_time=ago(10 - n)) for n in range(3, 0, -1)]

    body = llm.get("/api/llm/summary").json()

    assert body["complete"] is True
    assert body["calls"]["total"] == 3


@pytest.mark.parametrize(
    ("after", "complete"),
    [
        pytest.param(llm_span(1, start_time=ago(9)), False, id="another-call"),
        # The server has a next page, but nothing on it is a readable call.
        pytest.param({"span_kind": "LLM", "start_time": ago(9)}, True, id="nothing-readable"),
    ],
)
def test_a_full_last_page_asks_for_one_more_call_to_tell_if_the_window_is_complete(
    llm: TestClient,
    fake: FakePhoenix,
    monkeypatch: pytest.MonkeyPatch,
    after: dict[str, Any],
    complete: bool,
) -> None:
    monkeypatch.setattr(summary_module, "SUMMARY_MAX_CALLS", 3)
    monkeypatch.setattr(summary_module, "SUMMARY_PAGE_SIZE", 3)
    fake.spans = [llm_span(n, start_time=ago(10 - n)) for n in range(4, 1, -1)] + [after]

    body = llm.get("/api/llm/summary").json()

    assert body["complete"] is complete
    assert body["calls"]["total"] == 3
    assert [r.url.params["limit"] for r in fake.spans_requests()] == ["3", "1"]


def test_the_summary_is_reused_for_a_minute_per_window(llm: TestClient, fake: FakePhoenix) -> None:
    fake.spans = [llm_span(1, start_time=ago(1))]
    first = llm.get("/api/llm/summary").json()
    fake.spans = []

    assert llm.get("/api/llm/summary").json() == first
    assert len(fake.spans_requests()) == 1
    # Another window is its own scan.
    assert llm.get("/api/llm/summary", params={"window": "1h"}).json()["calls"]["total"] == 0
    assert len(fake.spans_requests()) == 2


def test_a_project_that_does_not_exist_yet_has_an_all_zero_summary(open_app: OpenApp) -> None:
    with open_app(phoenix_project="nothing-yet") as c:
        response = c.get("/api/llm/summary")

    assert response.status_code == 200
    assert response.json()["calls"]["total"] == 0
    assert response.json()["complete"] is True


def test_a_failure_on_a_later_page_is_a_502_not_a_partial_summary(
    llm: TestClient, fake: FakePhoenix, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(summary_module, "SUMMARY_PAGE_SIZE", 1)
    fake.spans = [llm_span(2, start_time=ago(1)), llm_span(1, start_time=ago(2))]
    real = fake._spans

    def second_page_fails(request: httpx2.Request) -> httpx2.Response:
        if request.url.params.get("cursor"):
            return httpx2.Response(500, text="internal detail")
        return real(request)

    monkeypatch.setattr(fake, "_spans", second_page_fails)

    response = llm.get("/api/llm/summary")

    assert response.status_code == 502
    assert response.json() == GENERIC_FAILURE
