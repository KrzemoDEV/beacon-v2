"""Beacon's own OpenRouter calls exported to Phoenix (beacon.llm.export).

The fake OpenRouter answers the calls and the fake Phoenix takes the spans; no
test touches the network. ``run`` closes the client, which waits for the
exports in flight, so every span has arrived when it returns.
"""

import asyncio
import logging
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from beacon.ai import client as ai_client
from beacon.ai.endpoints import CALLER_CHAT, CALLER_SUMMARY
from beacon.config import Settings
from beacon.llm import export
from beacon.llm.phoenix import PhoenixClient
from beacon.llm.spans import parse_detail
from beacon.secret_scan import WITHHELD
from tests.fakes.fake_phoenix import PROJECT_NAME, FakePhoenix
from tests.fakes.openai_server import FakeOpenAI, Reply, ToolCall
from tests.test_openrouter import KEY, REMOTE, REMOTE_TWO, chat, run, with_openrouter

EXPORT_KEY = "phx-export-0123456789"
SECRET = "sk-" + "x" * 30


@pytest.fixture
def fake_openrouter(monkeypatch: pytest.MonkeyPatch) -> FakeOpenAI:
    fake = FakeOpenAI(models=[REMOTE, REMOTE_TWO])
    monkeypatch.setattr(ai_client, "openrouter_transport", fake.transport())
    return fake


@pytest.fixture
def phoenix(monkeypatch: pytest.MonkeyPatch) -> FakePhoenix:
    fake = FakePhoenix(key=EXPORT_KEY)
    monkeypatch.setattr(export, "transport", fake.transport())
    return fake


@pytest.fixture
def export_settings(
    ai_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> Settings:
    return with_openrouter(
        ai_settings,
        openrouter_purposes="beacon.chat,beacon.summary",
        phoenix_url="http://phoenix.test",
        phoenix_export_openrouter=True,
        phoenix_export_api_key=SecretStr(EXPORT_KEY),
    )


def posted(phoenix: FakePhoenix) -> list[dict[str, Any]]:
    assert all(project == PROJECT_NAME for project, _ in phoenix.created)
    return [span for _, span in phoenix.created]


USER = [{"role": "user", "content": f"deploy with token {SECRET}"}]


def test_export_needs_a_phoenix_url() -> None:
    with pytest.raises(ValidationError, match="BEACON_PHOENIX_URL"):
        Settings(phoenix_export_openrouter=True)


def test_a_streamed_openrouter_call_becomes_one_masked_span_the_tab_reads(
    export_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> None:
    fake_openrouter.script.append(Reply(text=f"done, kept {SECRET}"))

    async def go(client: ai_client.AiClient) -> Any:
        return [c async for c in client.stream_chat(model=REMOTE, messages=USER)]

    run(export_settings, go)

    (span,) = posted(phoenix)
    attrs = span["attributes"]
    assert span["span_kind"] == "LLM" and span["status_code"] == "OK"
    assert attrs["llm.model_name"] == REMOTE
    assert attrs["llm.provider"] == "openrouter"
    assert attrs["user.id"] == CALLER_CHAT
    assert attrs["llm.input_messages.0.message.content"] == f"deploy with token {WITHHELD}"
    assert attrs["llm.output_messages.0.message.content"] == f"done, kept {WITHHELD}"
    assert attrs["llm.finish_reason"] == "stop"
    assert attrs["llm.token_count.completion"] == 5
    # Neither the secret nor either key went anywhere near Phoenix.
    body = phoenix.requests[-1].content.decode()
    assert SECRET not in body and KEY not in body and EXPORT_KEY not in body
    assert phoenix.requests[-1].headers["authorization"] == f"Bearer {EXPORT_KEY}"

    # Read back as Audit -> LLM calls reads it (with its own read key).
    phoenix.key = "phx-read-0123456789"
    reader = export_settings.model_copy(update={"phoenix_api_key": SecretStr(phoenix.key)})
    detail = asyncio.run(
        PhoenixClient(reader, transport=phoenix.transport()).get_call(span["context"]["span_id"])
    )
    assert detail is not None
    assert (detail.call.model, detail.call.caller, detail.call.status) == (
        REMOTE,
        CALLER_CHAT,
        "ok",
    )
    assert detail.output[0].text == f"done, kept {WITHHELD}"


def test_streamed_tool_calls_are_in_the_span(
    export_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> None:
    fake_openrouter.script.append(Reply(tool_calls=[ToolCall("list_sessions", {"limit": 3})]))

    run(export_settings, lambda client: chat(client, REMOTE))

    (span,) = posted(phoenix)
    prefix = "llm.output_messages.0.message.tool_calls.0.tool_call.function"
    assert span["attributes"][f"{prefix}.name"] == "list_sessions"
    assert span["attributes"][f"{prefix}.arguments"] == '{"limit": 3}'
    assert span["attributes"]["llm.finish_reason"] == "tool_calls"


def test_a_completion_for_an_allowed_purpose_is_exported(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    run(export_settings, lambda client: client.complete_text(model=REMOTE, messages=USER))

    (span,) = posted(phoenix)
    assert span["attributes"]["user.id"] == CALLER_SUMMARY
    assert span["attributes"]["llm.token_count.total"] == 15


@pytest.mark.parametrize("streamed", [True, False], ids=["streamed", "completion"])
def test_what_openrouter_charged_is_in_the_span(
    export_settings: Settings,
    fake_openrouter: FakeOpenAI,
    phoenix: FakePhoenix,
    streamed: bool,
) -> None:
    fake_openrouter.script.append(Reply(text="done", content="done", cost=0.00213))

    async def complete(client: ai_client.AiClient) -> Any:
        return await client.complete_text(model=REMOTE, messages=USER)

    run(export_settings, (lambda client: chat(client, REMOTE)) if streamed else complete)

    (span,) = posted(phoenix)
    assert span["attributes"]["llm.cost.total"] == 0.00213


def test_a_server_that_reports_no_cost_leaves_the_span_without_one(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    run(export_settings, lambda client: chat(client, REMOTE))

    (span,) = posted(phoenix)
    assert "llm.cost.total" not in span["attributes"]


@pytest.mark.parametrize("streamed", [True, False], ids=["streamed", "completion"])
def test_who_answered_and_what_it_thought_are_in_the_span(
    export_settings: Settings,
    fake_openrouter: FakeOpenAI,
    phoenix: FakePhoenix,
    streamed: bool,
) -> None:
    fake_openrouter.script.append(
        Reply(
            text="done",
            content="done",
            provider="Some Host",
            reasoning=f"keep {SECRET} out",
            reasoning_tokens=4,
        )
    )

    async def complete(client: ai_client.AiClient) -> Any:
        return await client.complete_text(model=REMOTE, messages=USER)

    run(export_settings, (lambda client: chat(client, REMOTE)) if streamed else complete)

    (span,) = posted(phoenix)
    attrs = span["attributes"]
    assert attrs["metadata.upstream_provider"] == "Some Host"
    assert attrs["metadata.generation_id"] == "chatcmpl-fake"
    assert attrs["llm.response.model_name"] == REMOTE
    assert attrs["llm.token_count.completion_details.reasoning"] == 4
    part = "llm.output_messages.0.message.contents.0.message_content"
    assert (attrs[f"{part}.type"], attrs[f"{part}.text"]) == (
        "reasoning",
        f"keep {WITHHELD} out",
    )
    assert "metadata.text_cut_chars" not in attrs


def test_an_answer_cut_off_while_thinking_is_an_error_and_its_thinking_is_no_answer(
    export_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> None:
    fake_openrouter.script.append(Reply(finish_reason="length", reasoning="round and round"))

    with pytest.raises(ai_client.AiFailed):
        run(
            export_settings,
            lambda client: client.complete_json(
                model=REMOTE, messages=USER, schema={}, timeout_seconds=5, caller=CALLER_CHAT
            ),
        )

    (span,) = posted(phoenix)
    assert span["status_code"] == "ERROR"
    assert span["status_message"] == "the answer was cut off at max_tokens"
    detail = parse_detail(span)
    assert detail is not None
    assert [message.text for message in detail.output] == [""]


def test_a_shortened_prompt_says_how_much_is_missing(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    long = [{"role": "user", "content": "word " * 10_000}]

    run(export_settings, lambda client: client.complete_text(model=REMOTE, messages=long))

    (span,) = posted(phoenix)
    missing = 50_000 - export.EXPORT_TEXT_CHARS
    assert span["attributes"]["metadata.text_cut_chars"] == missing


def test_only_the_system_prompt_decides_the_prompt_version(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    def ask(system: str, user: str) -> None:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        run(export_settings, lambda c: c.complete_text(model=REMOTE, messages=messages))

    ask("Review the code.", "diff one")
    ask("Review the code.", "diff two")
    ask("Review the code twice.", "diff one")

    first, same, other = [s["attributes"]["metadata.system_prompt_sha"] for s in posted(phoenix)]
    assert first == same != other


def test_calls_inside_a_trace_hang_from_its_span_and_calls_outside_do_not(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    def the_trace() -> export.Trace:
        return export.Trace.of("job:1", name="a job", session="subject", metadata={"pr": 7})

    async def go(client: ai_client.AiClient) -> None:
        with export.tracing(the_trace()):
            await client.complete_text(model=REMOTE, messages=USER)
        await client.complete_text(model=REMOTE, messages=USER)
        # Built again, as another process would.
        started = export.utcnow()
        client.end_trace(
            the_trace(),
            export.Ending(started, started, output=f"kept {SECRET}", error="it broke"),
        )

    run(export_settings, go)

    spans = posted(phoenix)
    (root,) = [s for s in spans if s["span_kind"] == "CHAIN"]
    inside, outside = sorted(
        (s for s in spans if s["span_kind"] == "LLM"), key=lambda s: s["start_time"]
    )
    assert inside["context"]["trace_id"] == root["context"]["trace_id"]
    assert inside["parent_id"] == root["context"]["span_id"]
    assert inside["attributes"]["metadata.pr"] == root["attributes"]["metadata.pr"] == 7
    assert inside["attributes"]["session.id"] == root["attributes"]["session.id"] == "subject"
    assert (root["status_code"], root["status_message"]) == ("ERROR", "it broke")
    assert root["attributes"]["output.value"] == f"kept {WITHHELD}"
    assert outside["parent_id"] is None
    assert outside["context"]["trace_id"] != root["context"]["trace_id"]
    assert "session.id" not in outside["attributes"]


def test_a_failed_openrouter_call_is_an_error_span_with_our_sentence(
    export_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> None:
    fake_openrouter.script.append(Reply(status=402))

    with pytest.raises(ai_client.AiFailed) as failed:
        run(export_settings, lambda client: chat(client, REMOTE))

    (span,) = posted(phoenix)
    assert span["status_code"] == "ERROR"
    assert span["status_message"] == failed.value.message


def test_a_reader_that_stops_early_leaves_an_unfinished_span(
    export_settings: Settings, fake_openrouter: FakeOpenAI, phoenix: FakePhoenix
) -> None:
    fake_openrouter.script.append(Reply(text="one two three four five"))

    async def first_chunk_only(client: ai_client.AiClient) -> None:
        stream = client.stream_chat(model=REMOTE, messages=USER)
        async for _ in stream:
            break
        await stream.aclose()

    run(export_settings, first_chunk_only)

    (span,) = posted(phoenix)
    assert span["status_code"] == "UNSET"
    assert span["status_message"] == "cancelled before the answer was complete"


def test_local_calls_are_never_exported(export_settings: Settings, phoenix: FakePhoenix) -> None:
    run(export_settings, lambda client: chat(client, "test-orchestrator"))

    assert phoenix.created == []


def test_nothing_is_exported_with_the_switch_off(
    export_settings: Settings, phoenix: FakePhoenix
) -> None:
    off = export_settings.model_copy(update={"phoenix_export_openrouter": False})

    run(off, lambda client: chat(client, REMOTE))

    assert phoenix.requests == []


@pytest.mark.parametrize("failure", ["refused", "timeout", "status:403"])
def test_a_tracing_server_that_fails_never_fails_the_call(
    export_settings: Settings,
    phoenix: FakePhoenix,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    phoenix.failure = failure

    with caplog.at_level(logging.WARNING, logger="beacon.llm.export"):
        chunks = run(export_settings, lambda client: chat(client, REMOTE))

    assert chunks
    (record,) = [r for r in caplog.records if r.name == "beacon.llm.export"]
    assert record.getMessage().startswith("OpenRouter call not exported: ")
    assert EXPORT_KEY not in record.getMessage()


def test_calls_past_the_pending_limit_are_dropped_and_counted(
    export_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    exporter = export.SpanExporter(export_settings)
    recording = export.Recording(REMOTE, CALLER_CHAT, [], {})
    outcome = export.Outcome(recording.started_at)

    async def flood() -> None:
        for _ in range(export.MAX_PENDING + 2):
            exporter.send(recording, outcome)
        await exporter.close()

    with caplog.at_level(logging.WARNING, logger="beacon.llm.export"):
        asyncio.run(flood())

    dropped = [r.getMessage() for r in caplog.records if "behind" in r.getMessage()]
    assert dropped[-1].endswith("(2 so far)")
