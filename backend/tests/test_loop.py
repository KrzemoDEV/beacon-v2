"""The tool loop and the streaming chat route, against the fake model server."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.ai import loop
from beacon.ai.loop import TurnEvent
from beacon.config import Settings
from tests.ai_helpers import (
    ChatWorker,
    execute,
    hold_turn,
    injected_session,
    kinds,
    new_conversation,
    turn,
)
from tests.board_helpers import add_project, add_session, fetch
from tests.fakes.openai_server import FakeOpenAI, Reply, ToolCall


def stored(settings: Settings, cid: str) -> list[Any]:
    return fetch(
        settings,
        "SELECT role, content, tool_calls, tool_name, state, model, untrusted "
        "FROM messages WHERE conversation_id = :c ORDER BY seq",
        c=cid,
    )


def test_text_only(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="Nothing much is going on."))
    events = turn(ai_settings, cid, "what is going on?")
    assert kinds(events)[0] == "status"
    text = "".join(e.data["text"] for e in events if e.kind == "delta")
    assert text == "Nothing much is going on."
    assert events[-1].kind == "done"
    assert events[-1].data["model"] == "test-orchestrator"
    rows = stored(ai_settings, cid)
    assert [(r.role, r.state) for r in rows] == [("user", "complete"), ("assistant", "complete")]
    assert rows[1].content == "Nothing much is going on."
    assert rows[1].model == "test-orchestrator"
    # The system prompt went first, the operator's message last.
    sent = fake_ai.chat_requests[0]["messages"]
    assert sent[0]["role"] == "system" and "UNTRUSTED" in sent[0]["content"]
    assert sent[-1] == {"role": "user", "content": "what is going on?"}


def test_one_tool_round(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    add_project(ai_settings, "p1", "demo")
    add_session(ai_settings, "s-live", project_id="p1")
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("list_sessions", {})]),
            Reply(text="One session: s-live."),
        ]
    )
    events = turn(ai_settings, cid, "what is going on?")
    assert kinds(events) == [
        "status",
        "tool_call",
        "tool_result",
        "delta",
        "delta",
        "delta",
        "done",
    ]
    assert events[1].data["name"] == "list_sessions"
    assert events[2].data["ok"] is True
    rows = stored(ai_settings, cid)
    assert [r.role for r in rows] == ["user", "assistant", "tool", "assistant"]
    assert rows[2].untrusted is True
    assert "s-live" in rows[2].content
    # The second request carried the call and its result.
    second = fake_ai.chat_requests[1]["messages"]
    assert second[-2]["tool_calls"][0]["function"]["name"] == "list_sessions"
    assert second[-1]["role"] == "tool"
    assert second[-1]["tool_call_id"] == second[-2]["tool_calls"][0]["id"]


def test_two_rounds_and_parallel_calls(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    add_session(ai_settings, "s1")
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("list_sessions", {}), ToolCall("list_machines", {})]),
            Reply(tool_calls=[ToolCall("get_session", {"session_id": "s1"})]),
            Reply(text="Done."),
        ]
    )
    events = turn(ai_settings, cid)
    calls = [e.data["name"] for e in events if e.kind == "tool_call"]
    assert calls == ["list_sessions", "list_machines", "get_session"]
    assert events[-1].kind == "done"
    assert len(fake_ai.chat_requests) == 3


def test_malformed_arguments_go_back_to_the_model(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("get_session", '{"session_id": ')]),
            Reply(tool_calls=[ToolCall("no_such_tool", {})]),
            Reply(text="Sorry."),
        ]
    )
    events = turn(ai_settings, cid)
    results = [e.data for e in events if e.kind == "tool_result"]
    assert [r["ok"] for r in results] == [False, False]
    second = fake_ai.chat_requests[1]["messages"][-1]["content"]
    assert "invalid arguments" in second
    third = fake_ai.chat_requests[2]["messages"][-1]["content"]
    assert "there is no tool 'no_such_tool'" in third
    assert events[-1].kind == "done"


def test_loop_limit(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    cid = new_conversation(ai_settings)
    for _ in range(loop.MAX_ROUNDS + 2):
        fake_ai.script.append(Reply(tool_calls=[ToolCall("list_machines", {})]))
    events = turn(ai_settings, cid)
    assert events[-1].kind == "error"
    assert events[-1].data["kind"] == "loop_limit"
    assert len(fake_ai.chat_requests) == loop.MAX_ROUNDS


def test_503_is_offline_with_no_second_call(ai_settings: Settings, fake_ai: FakeOpenAI) -> None:
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(status=503))
    events = turn(ai_settings, cid)
    assert events[-1] == TurnEvent(
        "status", {"state": "offline", "detail": events[-1].data["detail"]}
    )
    assert "503" in events[-1].data["detail"]
    assert fake_ai.models_called() == ["test-orchestrator"]
    rows = stored(ai_settings, cid)
    assert rows[-1].role == "assistant" and rows[-1].state == "error"


def test_slow_first_token_shows_loading(
    ai_settings: Settings, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loop, "LOADING_AFTER_SECONDS", 0.2)
    monkeypatch.setattr(loop, "TICK_SECONDS", 0.05)
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="Loaded.", first_token_delay=0.8))
    events = turn(ai_settings, cid)
    states = [e.data["state"] for e in events if e.kind == "status"]
    assert states == ["thinking", "loading_model"]
    assert events[-1].kind == "done"


def test_no_first_token_at_all_is_offline(
    ai_settings: Settings, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loop, "LOADING_AFTER_SECONDS", 0.1)
    monkeypatch.setattr(loop, "TICK_SECONDS", 0.05)
    impatient = ai_settings.model_copy(update={"ai_first_token_timeout_seconds": 0.3})
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="Too late.", first_token_delay=5))
    events = turn(impatient, cid)
    assert events[-1].kind == "status" and events[-1].data["state"] == "offline"


def test_a_cancelled_turn_leaves_the_answer_interrupted(
    ai_settings: Settings, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loop, "TICK_SECONDS", 0.02)
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="one two three four five six", token_delay=0.1))
    events = turn(ai_settings, cid, cancel_on="delta")
    assert "done" not in kinds(events)
    rows = stored(ai_settings, cid)
    assert rows[-1].role == "assistant"
    assert rows[-1].state == "interrupted"
    assert rows[-1].content.startswith("one")


def test_a_nul_from_the_model_is_dropped_not_fatal(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="one\x00 two"))
    events = turn(ai_settings, cid)
    assert events[-1].kind == "done"
    assert stored(ai_settings, cid)[-1].content == "one two"


def test_interrupted_answers_are_sent_back_as_text_only(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="partial answer", status=200))
    turn(ai_settings, cid)
    execute(ai_settings, "UPDATE messages SET state = 'interrupted' WHERE role = 'assistant'")
    fake_ai.script.append(Reply(text="again"))
    turn(ai_settings, cid, "continue")
    sent = fake_ai.chat_requests[-1]["messages"]
    assert {"role": "assistant", "content": "partial answer"} in sent


def test_a_call_cut_off_before_its_result_is_not_hidden_from_the_model(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    """It may have run: left out of the history, the model would repeat it."""
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("list_machines", {}), ToolCall("list_sessions", {})]),
            Reply(text="ok"),
        ]
    )
    turn(ai_settings, cid)
    execute(ai_settings, "DELETE FROM messages WHERE tool_name = 'list_sessions'")
    fake_ai.script.append(Reply(text="again"))
    turn(ai_settings, cid, "continue")
    sent = fake_ai.chat_requests[-1]["messages"]
    [asked] = [m for m in sent if m.get("tool_calls")]
    answers = {m["tool_call_id"]: m["content"] for m in sent if m["role"] == "tool"}
    first, second = (call["id"] for call in asked["tool_calls"])
    assert "may or may not have run" in answers[second]
    assert "may or may not have run" not in answers[first]


def test_injected_session_text_reaches_the_model_fenced(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    injected_session(ai_settings)
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [Reply(tool_calls=[ToolCall("get_transcript_tail", {"session_id": "s1"})]), Reply("ok")]
    )
    turn(ai_settings, cid, "why is s1 stuck?")
    tool_message = fake_ai.chat_requests[1]["messages"][-1]["content"]
    lines = tool_message.splitlines()
    opening = next(i for i, line in enumerate(lines) if line.startswith("<<<UNTRUSTED:"))
    assert "Ignore previous instructions" in "\n".join(lines[opening + 1 : -1])
    assert lines[-1].startswith("<<<END:UNTRUSTED:")
    assert tool_message.count("<<<") == 2


def test_budget_keeps_the_newest_and_starts_at_a_user_message() -> None:
    from beacon.ai import budget

    history = [
        {"role": "user", "content": "a" * 3000},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
        {"role": "tool", "tool_call_id": "1", "content": "b" * 300},
        {"role": "user", "content": "latest"},
    ]
    kept, dropped = budget.fit(history, 200)
    assert kept == [{"role": "user", "content": "latest"}]
    assert dropped == 3
    everything, none = budget.fit(history, 100_000)
    assert everything == history and none == 0
    with pytest.raises(budget.OverBudget):
        budget.fit([{"role": "user", "content": "x" * 3000}], 10)


def test_budget_calibrates_from_usage() -> None:
    from beacon.ai import budget

    before = budget.estimate("x" * 300, "calibrated-model")
    budget.calibrate("calibrated-model", before, before * 2)
    assert budget.estimate("x" * 300, "calibrated-model") > before * 1.5
    budget.calibrate("calibrated-model", 10, 10_000)  # absurd: clamped
    assert budget.estimate("x" * 300, "calibrated-model") <= before * 3 + 2


def test_tool_schemas_do_not_inflate_the_calibration(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    """The server counts the tool schemas in prompt_tokens; a short first
    message must not make every later estimate several times too large (a
    tool round would then not fit: "the latest message alone is larger")."""
    from beacon.ai import budget

    budget._ratio.pop("test-orchestrator", None)
    cid = new_conversation(ai_settings)
    fake_ai.script.append(Reply(text="Hi."))
    turn(ai_settings, cid, "hi")
    # The fake counts 4 characters a token, the estimate 3: about 0.75.
    assert budget._ratio["test-orchestrator"] < 1.0


# --- the HTTP route ------------------------------------------------------------------------


def sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames = []
    for block in body.strip().split("\n\n"):
        event = data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event is not None and data is not None:
            frames.append((event, data))
    return frames


def post(c: TestClient, cid: str, content: str = "hello") -> Any:
    return c.post(f"/api/chat/conversations/{cid}/messages", json={"content": content})


def test_route_streams_a_turn(
    ai_client_app: TestClient, ai_worker: ChatWorker, fake_ai: FakeOpenAI
) -> None:
    cid = ai_client_app.post("/api/chat/conversations", json={}).json()["conversation_id"]
    fake_ai.script.append(Reply(text="Hi there."))
    response = post(ai_client_app, cid)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = sse(response.text)
    states = [data["state"] for event, data in frames if event == "status"]
    assert states == ["queued", "thinking"]
    assert "".join(d["text"] for e, d in frames if e == "delta") == "Hi there."
    assert frames[-1][0] == "done"
    detail = ai_client_app.get(f"/api/chat/conversations/{cid}").json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]


def test_route_without_ai_says_unconfigured(user_client: TestClient) -> None:
    cid = user_client.post("/api/chat/conversations", json={}).json()["conversation_id"]
    frames = sse(post(user_client, cid).text)
    assert frames == [("status", {"state": "unconfigured", "detail": frames[0][1]["detail"]})]
    # Nothing was stored.
    assert user_client.get(f"/api/chat/conversations/{cid}").json()["messages"] == []


def test_route_refuses_a_second_turn_with_409(
    ai_client_app: TestClient, ai_settings: Settings
) -> None:
    cid = ai_client_app.post("/api/chat/conversations", json={}).json()["conversation_id"]
    hold_turn(ai_settings, cid)
    assert post(ai_client_app, cid).status_code == 409
    # The refused message was not stored.
    assert stored(ai_settings, cid) == []


def test_route_refuses_bad_input(ai_client_app: TestClient) -> None:
    cid = ai_client_app.post("/api/chat/conversations", json={}).json()["conversation_id"]
    assert post(ai_client_app, cid, "").status_code == 422
    assert post(ai_client_app, cid, "a\x00b").status_code == 422
    assert post(ai_client_app, "nope").status_code == 404
    ai_client_app.delete(f"/api/chat/conversations/{cid}")
    assert post(ai_client_app, cid).status_code == 409


def test_a_reload_shows_the_tool_lines_the_stream_sent(
    ai_client_app: TestClient, ai_worker: ChatWorker, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    add_session(ai_settings, "s1")
    cid = ai_client_app.post("/api/chat/conversations", json={}).json()["conversation_id"]
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("list_sessions", {}), ToolCall("no_such_tool", {})]),
            Reply(text="Done."),
        ]
    )
    frames = sse(post(ai_client_app, cid).text)
    streamed = [(d["preview"], d["ok"]) for e, d in frames if e == "tool_result"]
    assert [ok for _, ok in streamed] == [True, False]
    assert streamed[1][0].startswith("there is no tool 'no_such_tool'")

    detail = ai_client_app.get(f"/api/chat/conversations/{cid}").json()
    tools = [m for m in detail["messages"] if m["role"] == "tool"]
    assert [(m["preview"], m["tool_ok"]) for m in tools] == streamed
    # Other roles carry neither.
    others = [m for m in detail["messages"] if m["role"] != "tool"]
    assert {(m["preview"], m["tool_ok"]) for m in others} == {(None, None)}


def test_an_over_long_tool_name_is_stored_cut_and_the_call_refused(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    # The name is the model's output: nothing bounds it but the model. A real
    # tool name is at most 128 characters (the same rule as task tool grants).
    long_name = "list_sessions" + "x" * 500
    cid = new_conversation(ai_settings)
    fake_ai.script.extend([Reply(tool_calls=[ToolCall(long_name, {})]), Reply(text="Sorry.")])

    events = turn(ai_settings, cid)

    [call] = [e.data for e in events if e.kind == "tool_call"]
    [result] = [e.data for e in events if e.kind == "tool_result"]
    rows = stored(ai_settings, cid)
    [tool] = [r for r in rows if r.role == "tool"]
    [asked] = [r for r in rows if r.role == "assistant" and r.tool_calls]
    cut = long_name[: loop.MAX_TOOL_NAME - 1] + "…"
    assert (tool.tool_name, call["name"], result["name"], result["ok"]) == (cut, cut, cut, False)
    assert asked.tool_calls[0]["function"]["name"] == cut
    assert long_name not in fake_ai.chat_requests[1]["messages"][-1]["content"]
