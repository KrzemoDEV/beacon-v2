"""OpenRouter as a second model endpoint: settings, routing, purposes, status.

Two fake servers stand in for the two endpoints (``fake_ai`` is the local one,
``fake_openrouter`` is OpenRouter); no test touches the network.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from beacon.ai import client as ai_client
from beacon.ai.endpoints import LOCAL, OPENROUTER
from beacon.api.llm import endpoint_of_call
from beacon.config import Settings
from beacon.main import create_app
from tests.ai_helpers import new_conversation, turn
from tests.conftest import PASSWORD
from tests.fakes.openai_server import FakeOpenAI, Reply

KEY = "sk-or-SECRET-0123"
REMOTE = "anthropic/claude-test"
REMOTE_TWO = "openai/gpt-test"
LOCAL_KEY = "sk-test-secret-key"


@pytest.fixture
def fake_openrouter(monkeypatch: pytest.MonkeyPatch) -> FakeOpenAI:
    """The fake OpenRouter, wired in place of real HTTP for its client."""
    fake = FakeOpenAI(models=[REMOTE, REMOTE_TWO, "some/other-model"])
    monkeypatch.setattr(ai_client, "openrouter_transport", fake.transport())
    return fake


def with_openrouter(settings: Settings, **update: Any) -> Settings:
    """``settings`` (AI on, against the fake) with OpenRouter set up."""
    return settings.model_copy(
        update={
            "openrouter_api_key": SecretStr(KEY),
            "openrouter_models": f"{REMOTE},{REMOTE_TWO}",
            "openrouter_purposes": "beacon.chat",
            # The fake serves /v1/..., as OpenRouter's /api/v1 would.
            "openrouter_base_url": "http://openrouter.test/v1",
            **update,
        }
    )


@pytest.fixture
def or_settings(ai_settings: Settings, fake_openrouter: FakeOpenAI) -> Settings:
    return with_openrouter(ai_settings)


def run(settings: Settings, call: Callable[[ai_client.AiClient], Awaitable[Any]]) -> Any:
    """Run ``call(client)`` on a fresh client, closing it after."""
    client = ai_client.AiClient(settings)

    async def go() -> Any:
        try:
            return await call(client)
        finally:
            await client.close()

    return asyncio.run(go())


async def chat(client: ai_client.AiClient, model: str) -> list[Any]:
    return [c async for c in client.stream_chat(model=model, messages=[])]


def login(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


@pytest.fixture
def or_app(or_settings: Settings) -> Iterator[TestClient]:
    yield from login(or_settings)


# --- settings: fail closed ---------------------------------------------------------

BASE: dict[str, Any] = {"ai_base_url": "http://llm.test/v1", "ai_model": "local-a"}
FULL: dict[str, Any] = {
    **BASE,
    "openrouter_api_key": KEY,
    "openrouter_models": REMOTE,
    "openrouter_purposes": "beacon.chat",
}


def test_the_brief_of_a_review_goes_to_openrouter_only_when_beacon_review_is_named() -> None:
    briefs = "deepseek/deepseek-v4.1-flash-1214"
    chat_only = Settings(**FULL)
    assert (chat_only.review_brief_enabled, chat_only.endpoint_of(briefs)) == (False, "local")

    named = Settings(**{**FULL, "openrouter_purposes": "beacon.chat,beacon.review"})
    assert (named.review_brief_enabled, named.endpoint_of(briefs)) == (True, "openrouter")
    # It writes briefs; it does not join the chat's models.
    assert named.review_brief_model == briefs
    assert briefs not in named.ai_model_list
    both = {**FULL, "ai_models": briefs, "openrouter_purposes": "beacon.chat,beacon.review"}
    with pytest.raises(ValidationError, match="also a local model"):
        Settings(**both)


@pytest.mark.parametrize("name", ["review_model", "review_second_model", "review_brief_model"])
@pytest.mark.parametrize("model", ["vendor/m:online", "vendor/m-abliterated", "-flag/m"])
def test_a_review_model_the_machines_would_refuse_is_refused_at_start(
    name: str, model: str
) -> None:
    provider = "" if name == "review_brief_model" else "openrouter/"
    with pytest.raises(ValidationError):
        Settings(**{name: provider + model if model[0] != "-" else model})


def test_nothing_set_means_no_openrouter_anywhere() -> None:
    settings = Settings(**BASE, ai_models="local-b")
    assert settings.openrouter_enabled is False
    assert settings.ai_model_list == ["local-a", "local-b"]
    assert settings.openrouter_purpose_set == frozenset()
    assert settings.endpoint_of(REMOTE) == LOCAL
    assert ai_client.AiClient(settings).endpoints == [LOCAL]


@pytest.mark.parametrize(
    "missing", ["openrouter_api_key", "openrouter_models", "openrouter_purposes"]
)
def test_half_a_setup_is_refused_at_start(missing: str) -> None:
    with pytest.raises(ValidationError, match=f"not set: BEACON_{missing.upper()}"):
        Settings(**{k: v for k, v in FULL.items() if k != missing})


def test_a_blank_key_is_no_key() -> None:
    with pytest.raises(ValidationError, match="BEACON_OPENROUTER_API_KEY"):
        Settings(**{**FULL, "openrouter_api_key": "   "})


def test_openrouter_needs_the_local_endpoint() -> None:
    with pytest.raises(ValidationError, match="BEACON_AI_BASE_URL"):
        Settings(
            openrouter_api_key=KEY, openrouter_models=REMOTE, openrouter_purposes="beacon.chat"
        )


@pytest.mark.parametrize(
    ("purposes", "problem"),
    [
        ("beacon.alert", "needs beacon.chat"),
        ("beacon.chat,beacon.search", "'beacon.search' is not one of"),
        ("beacon.chat,beacon.kb-index", "'beacon.kb-index' is not one of"),
        ("beacon.chat,chat", "'chat' is not one of"),
    ],
)
def test_purposes_are_a_closed_list_and_embeddings_are_not_on_it(
    purposes: str, problem: str
) -> None:
    with pytest.raises(ValidationError, match=problem):
        Settings(**{**FULL, "openrouter_purposes": purposes})


def test_a_model_name_runs_on_exactly_one_endpoint() -> None:
    with pytest.raises(ValidationError, match="also a local model"):
        Settings(**{**FULL, "ai_models": f"local-b,{REMOTE}"})
    with pytest.raises(ValidationError, match="also a local model"):
        Settings(**{**FULL, "ai_model": REMOTE})


def test_an_abliterated_model_is_refused() -> None:
    with pytest.raises(ValidationError, match="abliterated"):
        Settings(**{**FULL, "openrouter_models": f"{REMOTE},vendor/model-Abliterated"})


def test_a_remote_fast_or_tier_model_needs_its_purposes() -> None:
    fast = {**FULL, "ai_fast_model": REMOTE}
    with pytest.raises(ValidationError, match="beacon.alert and beacon.summary"):
        Settings(**fast)
    ok = Settings(**{**fast, "openrouter_purposes": "beacon.chat,beacon.alert,beacon.summary"})
    assert ok.ai_fast == REMOTE

    tier = {**FULL, "ai_tier_models": f"strong={REMOTE}"}
    with pytest.raises(ValidationError, match="needs beacon.spec"):
        Settings(**tier)
    assert (
        Settings(**{**tier, "openrouter_purposes": "beacon.chat,beacon.spec"}).ai_tiers["strong"]
        == REMOTE
    )


def test_the_picker_lists_both_endpoints_models() -> None:
    settings = Settings(
        **{**FULL, "ai_models": "local-b", "openrouter_models": f"{REMOTE},{REMOTE_TWO}"}
    )
    assert settings.ai_model_list == ["local-a", "local-b", REMOTE, REMOTE_TWO]
    assert settings.ai_model_endpoints == {
        "local-a": LOCAL,
        "local-b": LOCAL,
        REMOTE: OPENROUTER,
        REMOTE_TWO: OPENROUTER,
    }
    assert settings.context_tokens_for(REMOTE) == settings.openrouter_context_tokens
    assert settings.context_tokens_for("local-a") == settings.ai_context_tokens


def test_the_key_is_not_in_the_settings_text() -> None:
    settings = Settings(**FULL)
    assert KEY not in repr(settings) and KEY not in str(settings)
    assert KEY not in settings.model_dump_json()


@pytest.mark.parametrize("value", ["a\nb", "x" * 201])
def test_an_attribution_header_is_one_short_line(value: str) -> None:
    with pytest.raises(ValidationError, match="BEACON_OPENROUTER_TITLE"):
        Settings(**{**FULL, "openrouter_title": value})


# --- routing ----------------------------------------------------------------------


def test_a_remote_model_goes_to_openrouter_only(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    fake_openrouter.script.append(Reply(text="from afar"))
    chunks = run(or_settings, lambda c: chat(c, REMOTE))

    assert "".join(ch.choices[0].delta.content or "" for ch in chunks if ch.choices) == "from afar"
    assert fake_openrouter.models_called() == [REMOTE]
    assert fake_openrouter.chat_requests[0]["user"] == "beacon.chat"
    assert fake_ai.chat_requests == []


def test_a_local_model_keeps_using_the_local_endpoint(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    run(or_settings, lambda c: chat(c, "test-orchestrator"))
    assert fake_ai.models_called() == ["test-orchestrator"]
    assert fake_openrouter.chat_requests == []


def test_each_endpoint_gets_its_own_key(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    async def both(c: ai_client.AiClient) -> None:
        await chat(c, REMOTE)
        await chat(c, "test-orchestrator")

    run(or_settings, both)
    assert fake_openrouter.request_headers[0]["authorization"] == f"Bearer {KEY}"
    assert fake_ai.request_headers[0]["authorization"] == f"Bearer {LOCAL_KEY}"


def test_a_failing_openrouter_never_reroutes_to_the_local_endpoint(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    fake_openrouter.script.append(Reply(status=503))
    with pytest.raises(ai_client.AiFailed) as info:
        run(or_settings, lambda c: chat(c, REMOTE))
    assert info.value.offline is True
    assert "OpenRouter" in info.value.message
    assert len(fake_openrouter.chat_requests) == 1  # no retry
    assert fake_ai.chat_requests == []


def test_a_failing_local_endpoint_never_reroutes_to_openrouter(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    fake_ai.down = True
    with pytest.raises(ai_client.AiFailed):
        run(or_settings, lambda c: chat(c, "test-orchestrator"))
    assert fake_openrouter.chat_requests == []
    assert fake_openrouter.request_headers == []


def test_a_turn_on_a_remote_model_stays_there_and_goes_offline_without_fallback(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    cid = new_conversation(or_settings)
    fake_openrouter.script.append(Reply(text="Hello from OpenRouter."))
    events = turn(or_settings, cid, "hi", model=REMOTE)
    assert events[-1].kind == "done" and events[-1].data["model"] == REMOTE
    assert fake_ai.chat_requests == []

    fake_openrouter.script.append(Reply(status=503))
    events = turn(or_settings, cid, "again", model=REMOTE)
    assert events[-1].kind == "status" and events[-1].data["state"] == "offline"
    assert "OpenRouter" in events[-1].data["detail"]
    assert fake_ai.chat_requests == []


def test_a_remote_conversation_is_trimmed_to_the_remote_window(
    or_settings: Settings, fake_openrouter: FakeOpenAI
) -> None:
    small = or_settings.model_copy(update={"openrouter_context_tokens": 2048})
    cid = new_conversation(small)
    events = turn(small, cid, "x " * 20_000, model=REMOTE)
    # The window is the remote one, not BEACON_AI_CONTEXT_TOKENS (32768): the
    # one huge message cannot fit it.
    assert events[-1].kind == "error"
    assert fake_openrouter.chat_requests == []


# --- purposes ---------------------------------------------------------------------


def test_a_purpose_that_was_not_allowed_sends_nothing_anywhere(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    # The fast model names an OpenRouter model, but only the chat was allowed
    # (the settings object skips start-up validation, as a later edit could).
    settings = or_settings.model_copy(update={"ai_fast_model": REMOTE})
    messages = [{"role": "user", "content": "hi"}]

    async def alert(c: ai_client.AiClient) -> str:
        return await c.complete_json(
            model=REMOTE, messages=messages, schema={"type": "object"}, timeout_seconds=5
        )

    async def summary(c: ai_client.AiClient) -> str:
        return await c.complete_text(model=REMOTE, messages=messages)

    for call, purpose in ((alert, "beacon.alert"), (summary, "beacon.summary")):
        with pytest.raises(ai_client.AiFailed, match=f"not allowed for {purpose}"):
            run(settings, call)
    assert fake_openrouter.chat_requests == [] and fake_ai.chat_requests == []


def test_an_allowed_purpose_goes_to_openrouter_with_its_own_caller_name(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    settings = or_settings.model_copy(
        update={"openrouter_purposes": "beacon.chat,beacon.alert,beacon.summary,beacon.spec"}
    )
    fake_openrouter.script.extend([Reply(content="{}"), Reply(text="ok"), Reply(content="{}")])
    messages = [{"role": "user", "content": "hi"}]

    async def calls(c: ai_client.AiClient) -> None:
        await c.complete_json(
            model=REMOTE, messages=messages, schema={"type": "object"}, timeout_seconds=5
        )
        await c.complete_text(model=REMOTE, messages=messages)
        await c.complete_json(
            model=REMOTE,
            messages=messages,
            schema={"type": "object"},
            timeout_seconds=5,
            caller="beacon.spec",
        )

    run(settings, calls)
    assert [r["user"] for r in fake_openrouter.chat_requests] == [
        "beacon.alert",
        "beacon.summary",
        "beacon.spec",
    ]
    assert fake_ai.chat_requests == []


def test_a_reasoning_effort_goes_to_openrouter_only(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    settings = or_settings.model_copy(update={"openrouter_purposes": "beacon.chat,beacon.spec"})
    fake_openrouter.script.append(Reply(content="{}"))
    fake_ai.script.append(Reply(content="{}"))
    messages = [{"role": "user", "content": "hi"}]

    async def both(c: ai_client.AiClient) -> None:
        for model in (REMOTE, "test-orchestrator"):
            await c.complete_json(
                model=model,
                messages=messages,
                schema={"type": "object"},
                timeout_seconds=5,
                caller="beacon.spec",
                reasoning_effort="low",
            )

    run(settings, both)
    assert fake_openrouter.chat_requests[0]["reasoning"] == {"effort": "low"}
    assert "reasoning" not in fake_ai.chat_requests[0]


def test_an_openrouter_answer_without_text_says_how_it_ended(
    or_settings: Settings, fake_openrouter: FakeOpenAI
) -> None:
    settings = or_settings.model_copy(update={"openrouter_purposes": "beacon.chat,beacon.spec"})
    fake_openrouter.script.append(Reply(content=""))

    async def spec(c: ai_client.AiClient) -> str:
        return await c.complete_json(
            model=REMOTE,
            messages=[{"role": "user", "content": "hi"}],
            schema={"type": "object"},
            timeout_seconds=5,
            caller="beacon.spec",
        )

    with pytest.raises(ai_client.AiFailed) as info:
        run(settings, spec)
    assert info.value.message == (
        "the model returned no text (OpenRouter: provider unknown, finish_reason stop)"
    )


def test_embeddings_are_always_local(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    # Even with a remote model named as the embedding model.
    settings = or_settings.model_copy(update={"ai_embed_model": REMOTE})

    async def embed(c: ai_client.AiClient) -> None:
        await c.embed(["doc"], caller="beacon.kb-index")
        await c.embed(["q"], query=True)

    run(settings, embed)
    assert [r["user"] for r in fake_ai.embed_requests] == ["beacon.kb-index", "beacon.search"]
    assert fake_openrouter.embed_requests == [] and fake_openrouter.request_headers == []


def test_without_openrouter_settings_a_remote_looking_name_is_just_local(
    ai_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    run(ai_settings, lambda c: chat(c, REMOTE))
    assert fake_ai.models_called() == [REMOTE]
    assert fake_openrouter.request_headers == []


def test_openrouter_unavailable_when_not_set_up(ai_settings: Settings) -> None:
    with pytest.raises(ai_client.AiUnavailable, match="OpenRouter is not configured"):
        ai_client.AiClient(ai_settings).sdk(OPENROUTER)


# --- attribution headers, errors, secrets --------------------------------------------


def test_attribution_headers_are_sent_only_when_configured(
    or_settings: Settings, fake_openrouter: FakeOpenAI
) -> None:
    run(or_settings, lambda c: chat(c, REMOTE))
    plain = fake_openrouter.request_headers[0]
    assert "http-referer" not in plain and "x-title" not in plain

    named = or_settings.model_copy(
        update={"openrouter_referer": "https://beacon.example", "openrouter_title": "Beacon"}
    )
    run(named, lambda c: chat(c, REMOTE))
    headers = fake_openrouter.request_headers[1]
    assert headers["http-referer"] == "https://beacon.example"
    assert headers["x-title"] == "Beacon"


@pytest.mark.parametrize(
    ("status", "words"),
    [
        (401, "rejected the API key"),
        (402, "no credit left"),
        (429, "rate limiting"),
    ],
)
def test_openrouters_401_402_429_are_plain_sentences(
    or_settings: Settings, fake_openrouter: FakeOpenAI, status: int, words: str
) -> None:
    fake_openrouter.script.append(Reply(status=status))
    with pytest.raises(ai_client.AiFailed) as info:
        run(or_settings, lambda c: chat(c, REMOTE))
    assert words in info.value.message and f"HTTP {status}" in info.value.message
    assert info.value.offline is False
    assert KEY not in info.value.message


def test_another_openrouter_error_names_openrouter(
    or_settings: Settings, fake_openrouter: FakeOpenAI
) -> None:
    fake_openrouter.script.append(Reply(status=400))
    with pytest.raises(ai_client.AiFailed) as info:
        run(or_settings, lambda c: chat(c, REMOTE))
    assert info.value.message.startswith("OpenRouter: HTTP 400")


def test_a_key_inside_an_error_text_is_replaced() -> None:
    failed = ai_client.failure(
        RuntimeError(f"bad credentials {KEY} for the account"),
        endpoint=OPENROUTER,
        key=SecretStr(KEY),
    )
    assert KEY not in failed.message and "[redacted]" in failed.message


def test_no_log_line_carries_the_key_or_the_text(
    or_settings: Settings,
    fake_openrouter: FakeOpenAI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    fake_openrouter.script.extend([Reply(text="fine"), Reply(status=401)])

    def ask(c: ai_client.AiClient) -> Any:
        return c.stream_chat(model=REMOTE, messages=[{"role": "user", "content": "SECRET-TEXT"}])

    async def two(c: ai_client.AiClient) -> None:
        async for _ in ask(c):
            pass
        with pytest.raises(ai_client.AiFailed):
            async for _ in ask(c):
                pass

    run(or_settings, two)
    logged = caplog.text
    assert "sending a beacon.chat request to OpenRouter" in logged
    assert KEY not in logged and "SECRET-TEXT" not in logged


# --- GET /api/ai/status -----------------------------------------------------------------


def test_status_reports_both_endpoints_separately(
    or_app: TestClient, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    body = or_app.get("/api/ai/status").json()

    local, remote = body["endpoints"]
    assert (local["endpoint"], local["remote"], local["reachable"]) == (LOCAL, False, True)
    assert local["models"] == ["test-orchestrator", "test-strong"]
    assert local["purposes"] is None
    assert (remote["endpoint"], remote["remote"], remote["reachable"]) == (OPENROUTER, True, True)
    assert remote["label"] == "OpenRouter"
    assert remote["models"] == [REMOTE, REMOTE_TWO]
    assert remote["purposes"] == ["beacon.chat"]
    # The top level is still the local endpoint's.
    assert body["reachable"] is True and body["checked_at"] == local["checked_at"]
    assert body["models"] == ["test-orchestrator", "test-strong", REMOTE, REMOTE_TWO]
    assert body["model_endpoints"] == {
        "test-orchestrator": LOCAL,
        "test-strong": LOCAL,
        REMOTE: OPENROUTER,
        REMOTE_TWO: OPENROUTER,
    }
    assert set(body["model_descriptions"]) == set(body["models"])
    assert KEY not in str(body) and LOCAL_KEY not in str(body)


def test_status_one_endpoint_down_does_not_hide_the_other(
    or_settings: Settings, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    fake_openrouter.down = True
    for c in login(or_settings):
        body = c.get("/api/ai/status").json()
    local, remote = body["endpoints"]
    assert local["reachable"] is True
    assert remote["reachable"] is False and "503" in remote["detail"]
    assert "OpenRouter" in remote["detail"] and KEY not in remote["detail"]
    assert body["reachable"] is True

    fake_openrouter.down = False
    fake_ai.down = True
    for c in login(or_settings):
        body = c.get("/api/ai/status").json()
    local, remote = body["endpoints"]
    assert (local["reachable"], remote["reachable"]) == (False, True)
    assert body["reachable"] is False


def test_status_caches_each_endpoint_for_15_seconds(
    or_app: TestClient, fake_ai: FakeOpenAI, fake_openrouter: FakeOpenAI
) -> None:
    first = or_app.get("/api/ai/status").json()
    fake_ai.down = fake_openrouter.down = True
    second = or_app.get("/api/ai/status").json()
    assert [e["reachable"] for e in second["endpoints"]] == [True, True]
    assert [e["checked_at"] for e in second["endpoints"]] == [
        e["checked_at"] for e in first["endpoints"]
    ]


def test_a_fresh_check_asks_only_after_the_floor(
    or_app: TestClient,
    fake_openrouter: FakeOpenAI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    or_app.get("/api/ai/status")
    fake_openrouter.down = True
    # Within the 2 s floor even a fresh check reuses the answer ...
    assert (
        or_app.get("/api/ai/status", params={"fresh": "true"}).json()["endpoints"][1]["reachable"]
        is True
    )
    # ... and past it asks again.
    monkeypatch.setattr(ai_client, "FRESH_FLOOR_SECONDS", 0.0)
    body = or_app.get("/api/ai/status", params={"fresh": "true"}).json()
    assert [e["reachable"] for e in body["endpoints"]] == [True, False]


def test_status_names_models_an_endpoint_does_not_list(
    or_settings: Settings, fake_openrouter: FakeOpenAI
) -> None:
    fake_openrouter.models = [REMOTE]
    for c in login(or_settings):
        body = c.get("/api/ai/status").json()
    assert body["endpoints"][1]["unlisted_models"] == [REMOTE_TWO]
    assert body["endpoints"][0]["unlisted_models"] == []


def test_status_without_openrouter_has_one_endpoint(ai_client_app: TestClient) -> None:
    body = ai_client_app.get("/api/ai/status").json()
    assert [e["endpoint"] for e in body["endpoints"]] == [LOCAL]
    assert set(body["model_endpoints"].values()) == {LOCAL}


def test_status_unconfigured_has_no_endpoints(user_client: TestClient) -> None:
    body = user_client.get("/api/ai/status").json()
    assert body["configured"] is False and body["endpoints"] == []


# --- the chat's model choice -------------------------------------------------------------


def test_a_conversation_may_pick_an_openrouter_model_and_only_an_offered_one(
    or_app: TestClient,
) -> None:
    created = or_app.post("/api/chat/conversations", json={"model": REMOTE})
    assert created.status_code == 201 and created.json()["model"] == REMOTE
    refused = or_app.post("/api/chat/conversations", json={"model": "some/other-model"})
    assert refused.status_code == 422
    assert REMOTE in refused.json()["detail"]


# --- the LLM calls tab's label -------------------------------------------------------------


def test_a_traced_call_is_labelled_by_the_endpoint_its_model_is_configured_on(
    or_settings: Settings,
) -> None:
    assert endpoint_of_call(or_settings, REMOTE, None) == OPENROUTER
    # A proxy alias whose upstream is an OpenRouter model.
    assert endpoint_of_call(or_settings, "strong-alias", REMOTE_TWO) == OPENROUTER
    assert endpoint_of_call(or_settings, "test-orchestrator", None) == LOCAL
    assert endpoint_of_call(or_settings, "test-fast", None) == LOCAL
    assert endpoint_of_call(or_settings, "test-embed", None) == LOCAL
    # Not a model of Beacon's: another client of the same proxy.
    assert endpoint_of_call(or_settings, "someone-elses", None) is None
    assert endpoint_of_call(or_settings, None, None) is None
