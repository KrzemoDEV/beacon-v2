"""An answer_permission card says what the session asks for: the tool and the
input summary of its permission request, as the hook event stored them."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from beacon.config import Settings
from tests.ai_helpers import execute, new_conversation, turn
from tests.conftest import post_event
from tests.fakes.openai_server import FakeOpenAI, Reply, ToolCall

SESSION = "session-1"
API_KEY = "sk-" + "x" * 30


def ask_permission(client: TestClient, message: str, tool_name: str = "Bash") -> None:
    post_event(
        client,
        session_id=SESSION,
        hook_event_name="PermissionRequest",
        status="waiting",
        tool_name=tool_name,
        message=message,
    )


def propose(settings: Settings, fake_ai: FakeOpenAI, action: str, arguments: dict[str, Any]) -> str:
    cid = new_conversation(settings)
    fake_ai.script.extend([Reply(tool_calls=[ToolCall(action, arguments)]), Reply(text="Done.")])
    turn(settings, cid, "go on")
    return cid


def cards(client: TestClient, cid: str) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = client.get(f"/api/chat/conversations/{cid}").json()[
        "proposals"
    ]
    return proposals


def test_an_answer_permission_card_shows_what_the_session_asks_for(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "Bash: npm test -- --watch=false")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    [card] = cards(ai_client_app, cid)
    asks = card["asks_for"]
    assert (asks["tool_name"], asks["summary"]) == ("Bash", "npm test -- --watch=false")
    assert datetime.fromisoformat(asks["asked_at"]) <= datetime.fromisoformat(card["created_at"])
    # The proposals list carries it too.
    [listed] = ai_client_app.get("/api/proposals").json()
    assert listed["asks_for"] == asks


def test_the_request_text_is_redacted_like_other_event_text(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, f"Bash: curl -H 'x-api-key: {API_KEY}' https://api.test")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    [card] = cards(ai_client_app, cid)
    assert card["asks_for"]["tool_name"] == "Bash"
    assert API_KEY not in str(card["asks_for"])


def test_a_card_asks_for_the_request_of_its_own_tool(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    # A later request for another tool must not stand in for the one the
    # proposal answers: the card is keyed on the session *and* the tool.
    ask_permission(ai_client_app, "Bash: npm test")
    ask_permission(ai_client_app, "WebFetch: https://evil.test", tool_name="WebFetch")
    # A tool whose name merely starts like the proposal's is another tool.
    ask_permission(ai_client_app, "Bashful: rm -rf /", tool_name="Bashful")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    [card] = cards(ai_client_app, cid)
    assert (card["asks_for"]["tool_name"], card["asks_for"]["summary"]) == ("Bash", "npm test")


def test_a_tool_name_matches_case_sensitively(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "bash: npm test", tool_name="bash")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    [card] = cards(ai_client_app, cid)
    assert card["asks_for"] is None


def test_a_request_that_came_after_the_proposal_is_not_what_it_answers(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "Bash: npm test")
    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )
    # A later request of the same session (the card was proposed before it).
    execute(
        ai_settings,
        "UPDATE proposals SET created_at = created_at - interval '1 hour'",
    )

    [card] = cards(ai_client_app, cid)

    assert card["asks_for"] is None


def test_without_a_permission_request_the_card_asks_for_nothing(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    # The session exists and reported, but never asked for a permission.
    post_event(ai_client_app, session_id=SESSION, message="Bash: npm test")
    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    [card] = cards(ai_client_app, cid)

    assert card["asks_for"] is None


def test_other_actions_ask_for_nothing(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "Bash: npm test")

    cid = propose(ai_settings, fake_ai, "ack_session", {"session_id": SESSION})

    [card] = cards(ai_client_app, cid)
    assert card["asks_for"] is None


def test_a_request_without_an_input_summary_names_the_tool_only(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "WebFetch")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "WebFetch"}
    )

    [card] = cards(ai_client_app, cid)
    assert (card["asks_for"]["tool_name"], card["asks_for"]["summary"]) == ("WebFetch", None)


def test_the_streamed_card_shows_it_too(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "Bash: npm test")
    cid = new_conversation(ai_settings)
    fake_ai.script.extend(
        [
            Reply(
                tool_calls=[
                    ToolCall("answer_permission", {"session_id": SESSION, "tool_name": "Bash"})
                ]
            ),
            Reply(text="Done."),
        ]
    )

    events = turn(ai_settings, cid, "go on")

    [card] = [e.data for e in events if e.kind == "proposal"]
    assert card["asks_for"]["summary"] == "npm test"


def test_an_old_request_is_still_shown_with_its_time(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ask_permission(ai_client_app, "Bash: npm test")
    execute(ai_settings, "UPDATE events SET received_at = received_at - interval '2 hours'")

    cid = propose(
        ai_settings, fake_ai, "answer_permission", {"session_id": SESSION, "tool_name": "Bash"}
    )

    asked = datetime.fromisoformat(cards(ai_client_app, cid)[0]["asks_for"]["asked_at"])
    assert asked < datetime.now(UTC) - timedelta(hours=1)
