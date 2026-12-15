"""AI settings, the client and GET /api/ai/status (against the fake server)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletionChunk
from pydantic import ValidationError

from beacon import config as ai_config
from beacon.ai import client as ai_client
from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import PASSWORD
from tests.fakes.openai_server import FakeOpenAI, Reply, ToolCall

KEY = "sk-test-secret-key"


def test_unconfigured_answers_200_configured_false(user_client: TestClient) -> None:
    response = user_client.get("/api/ai/status")
    assert response.status_code == 200
    assert response.json()["configured"] is False
    assert response.json()["reachable"] is None


def test_status_needs_login(client: TestClient) -> None:
    assert client.get("/api/ai/status").status_code == 401


def test_reachable_lists_models(ai_client_app: TestClient, fake_ai: FakeOpenAI) -> None:
    before = datetime.now(UTC)
    body = ai_client_app.get("/api/ai/status").json()
    assert body["configured"] is True
    assert body["reachable"] is True
    assert body["default_model"] == "test-orchestrator"
    assert body["fast_model"] == "test-fast"
    assert body["embed_model"] == "test-embed"
    assert body["models"] == ["test-orchestrator", "test-strong"]
    assert before <= datetime.fromisoformat(body["checked_at"]) <= datetime.now(UTC)
    assert KEY not in str(body)


def test_endpoint_down_is_unreachable(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    fake_ai.down = True
    with TestClient(create_app(ai_settings)) as c:
        c.post("/api/auth/login", json={"password": PASSWORD})
        body = c.get("/api/ai/status").json()
    assert body["configured"] is True
    assert body["reachable"] is False
    assert "503" in body["detail"]


def test_status_is_cached(ai_client_app: TestClient, fake_ai: FakeOpenAI) -> None:
    first = ai_client_app.get("/api/ai/status").json()
    fake_ai.down = True
    # Still the cached answer: the panel polls, the proxy is not hammered.
    second = ai_client_app.get("/api/ai/status").json()
    assert second["reachable"] is True
    assert second["checked_at"] == first["checked_at"]


def test_a_fresh_status_asks_the_endpoint_again(
    ai_client_app: TestClient, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = ai_client_app.get("/api/ai/status").json()
    fake_ai.down = True
    # The last check is older than the floor (shortened to "any age").
    monkeypatch.setattr(ai_client, "FRESH_FLOOR_SECONDS", 0.0)

    second = ai_client_app.get("/api/ai/status", params={"fresh": "true"}).json()

    assert second["reachable"] is False
    assert datetime.fromisoformat(second["checked_at"]) > datetime.fromisoformat(
        first["checked_at"]
    )


def test_a_fresh_status_within_two_seconds_of_the_last_check_is_the_cached_one(
    ai_client_app: TestClient, fake_ai: FakeOpenAI
) -> None:
    first = ai_client_app.get("/api/ai/status").json()
    fake_ai.down = True

    # "Check again" pressed in a loop does not reach the proxy more than every 2 s.
    for _ in range(3):
        assert ai_client_app.get("/api/ai/status", params={"fresh": "true"}).json() == first


def test_unconfigured_has_no_check_time(user_client: TestClient) -> None:
    assert user_client.get("/api/ai/status").json()["checked_at"] is None


def test_the_key_never_shows(ai_settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    assert KEY not in repr(ai_settings)
    assert KEY not in str(ai_settings.model_dump())
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(ai_settings)) as c:
        c.post("/api/auth/login", json={"password": PASSWORD})
        c.get("/api/ai/status")
    assert KEY not in caplog.text


def test_a_url_without_a_model_is_refused_at_start() -> None:
    with pytest.raises(ValidationError, match="BEACON_AI_MODEL"):
        Settings(ai_base_url="http://llm.test/v1")


def test_a_blank_url_is_off() -> None:
    assert Settings(ai_base_url="  ").ai_enabled is False


def test_model_list_puts_the_default_first() -> None:
    settings = Settings(ai_base_url="http://x/v1", ai_model="a", ai_models="b, a ,c")
    assert settings.ai_model_list == ["a", "b", "c"]
    assert settings.ai_fast == "a"


def test_status_describes_every_offered_model(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    settings = ai_settings.model_copy(
        update={"ai_model_notes": "test-strong=Slow, careful: for reviews"}
    )
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/login", json={"password": PASSWORD})
        body = c.get("/api/ai/status").json()
    assert body["model_descriptions"] == {
        "test-orchestrator": ai_config.DEFAULT_MODEL_NOTE,
        "test-strong": "Slow, careful: for reviews",
    }


def test_a_configured_note_replaces_a_roles_default() -> None:
    settings = Settings(
        ai_base_url="http://x/v1",
        ai_model="a",
        ai_models="b,f",
        ai_fast_model="f",
        ai_model_notes="a=Local, fast enough;",
    )
    assert settings.ai_model_descriptions == {
        "a": "Local, fast enough",
        "b": None,
        "f": ai_config.FAST_MODEL_NOTE,
    }


@pytest.mark.parametrize(
    ("notes", "problem"),
    [
        ("nobody=Not offered", "not one of the offered models"),
        ("a", "is not model=description"),
        ("a=", "is not model=description"),
        ("a=one;a=two", "named twice"),
        ("a=" + "x" * 121, "at most 120"),
        ("a=line\nbreak", "control character"),
    ],
    ids=["unknown-model", "no-separator", "empty", "twice", "too-long", "control-char"],
)
def test_bad_model_notes_are_refused_at_start(notes: str, problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        Settings(ai_base_url="http://x/v1", ai_model="a", ai_model_notes=notes)


def test_unconfigured_client_raises_unavailable() -> None:
    with pytest.raises(ai_client.AiUnavailable):
        ai_client.AiClient(Settings()).sdk()


# --- the client against the fake server ------------------------------------------


def _collect(client: ai_client.AiClient, **kwargs: Any) -> list[ChatCompletionChunk]:
    async def go() -> list[ChatCompletionChunk]:
        try:
            return [chunk async for chunk in client.stream_chat(**kwargs)]
        finally:
            await client.close()

    return asyncio.run(go())


def test_stream_chat_yields_text_and_tool_calls(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    fake_ai.script.append(Reply(text="Hello there", tool_calls=[ToolCall("list_sessions", {})]))
    chunks = _collect(
        ai_client.AiClient(ai_settings),
        model="test-orchestrator",
        messages=[{"role": "user", "content": "hi"}],
    )
    text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    assert text == "Hello there"
    names = [
        call.function.name
        for c in chunks
        if c.choices
        for call in c.choices[0].delta.tool_calls or []
        if call.function and call.function.name
    ]
    assert names == ["list_sessions"]
    assert fake_ai.models_called() == ["test-orchestrator"]


def test_a_503_is_offline_and_never_retried(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    fake_ai.script.append(Reply(status=503))
    with pytest.raises(ai_client.AiFailed) as info:
        _collect(ai_client.AiClient(ai_settings), model="test-orchestrator", messages=[])
    assert info.value.offline is True
    assert len(fake_ai.chat_requests) == 1


def test_a_400_is_a_failure_not_offline(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    fake_ai.script.append(Reply(status=400))
    with pytest.raises(ai_client.AiFailed) as info:
        _collect(ai_client.AiClient(ai_settings), model="test-orchestrator", messages=[])
    assert info.value.offline is False


def test_embed_normalises_and_prefixes_queries_only(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    settings = ai_settings.model_copy(update={"ai_embed_query_prefix": "Query: "})
    client = ai_client.AiClient(settings)

    async def go() -> tuple[list[list[float]], list[list[float]]]:
        try:
            return await client.embed(["doc"]), await client.embed(["q"], query=True)
        finally:
            await client.close()

    docs, queries = asyncio.run(go())
    assert len(docs[0]) == 1024
    assert abs(sum(v * v for v in docs[0]) - 1) < 1e-6
    assert fake_ai.embed_requests[0]["input"] == ["doc"]
    assert fake_ai.embed_requests[1]["input"] == ["Query: q"]
    assert len(queries[0]) == 1024


def test_embed_refuses_a_wrong_dimension(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    fake_ai.dimensions = 768
    client = ai_client.AiClient(ai_settings)

    async def go() -> None:
        try:
            await client.embed(["doc"])
        finally:
            await client.close()

    with pytest.raises(ai_client.AiFailed, match="768 dimensions"):
        asyncio.run(go())


# --- every request names its caller ----------------------------------------------


def _chat_calls() -> list[tuple[str, Callable[[ai_client.AiClient], Awaitable[Any]]]]:
    messages = [{"role": "user", "content": "hi"}]

    async def stream(client: ai_client.AiClient) -> Any:
        return [c async for c in client.stream_chat(model="test-orchestrator", messages=messages)]

    async def alert(client: ai_client.AiClient) -> Any:
        return await client.complete_json(
            model="test-fast", messages=messages, schema={"type": "object"}, timeout_seconds=5
        )

    async def summary(client: ai_client.AiClient) -> Any:
        return await client.complete_text(model="test-fast", messages=messages)

    return [("beacon.chat", stream), ("beacon.alert", alert), ("beacon.summary", summary)]


@pytest.mark.parametrize(("caller", "call"), _chat_calls(), ids=["chat", "alert", "summary"])
def test_each_chat_request_names_its_caller_in_the_user_field(
    ai_settings: Settings,
    fake_ai: FakeOpenAI,
    caller: str,
    call: Callable[[ai_client.AiClient], Awaitable[Any]],
) -> None:
    fake_ai.script.append(Reply(text="ok", content="{}"))
    client = ai_client.AiClient(ai_settings)

    async def go() -> None:
        try:
            await call(client)
        finally:
            await client.close()

    asyncio.run(go())

    assert [r["user"] for r in fake_ai.chat_requests] == [caller]


def test_a_search_embedding_names_its_caller(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    client = ai_client.AiClient(ai_settings)

    async def go() -> None:
        try:
            await client.embed(["q"], query=True)
        finally:
            await client.close()

    asyncio.run(go())

    assert [r["user"] for r in fake_ai.embed_requests] == ["beacon.search"]
