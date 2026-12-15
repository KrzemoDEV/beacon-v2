"""Step results: one line of a tool's output, sent by machines that opted in.

A result is untrusted text that may hold anything a tool printed, so it is clipped, and it is
dropped (not redacted) when the secret scan finds anything in it. The event is kept either way.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon import secret_scan
from beacon.config import Settings
from beacon.ingest.redaction import RESULT_LIMIT
from tests.board_helpers import fetch
from tests.conftest import auth_for, make_event

# Synthetic: built from repeated characters, not a real credential.
GITHUB_TOKEN = "ghp_" + "a1" * 20


def _post(client: TestClient, **overrides: Any) -> dict[str, Any]:
    fields = {"hook_event_name": "PostToolUse", "message": "Bash: uv run pytest", **overrides}
    event = make_event(**fields)
    response = client.post("/events", json=event, headers=auth_for(event))
    assert response.status_code == 204, response.text
    return event


def _stored(settings: Settings, event: dict[str, Any]) -> tuple[str | None, str | None]:
    """(``events.message``, ``events.result``) for ``event``; fails if it was not stored."""
    [row] = fetch(
        settings, "SELECT message, result FROM events WHERE event_id = :id", id=event["event_id"]
    )
    return row.message, row.result


def test_a_result_is_stored_with_its_event(user_client: TestClient, settings: Settings) -> None:
    event = _post(user_client, result="12 passed in 1.84s")

    assert _stored(settings, event) == ("Bash: uv run pytest", "12 passed in 1.84s")


def test_an_event_without_a_result_is_stored_as_before(
    user_client: TestClient, settings: Settings
) -> None:
    # What every reporter from before results, and every machine that did not opt in, sends.
    event = _post(user_client)

    assert _stored(settings, event) == ("Bash: uv run pytest", None)


def test_an_over_long_result_is_clipped_not_refused(
    user_client: TestClient, settings: Settings
) -> None:
    event = _post(user_client, result="passed " * 200)

    _, result = _stored(settings, event)
    assert result == ("passed " * 200)[: RESULT_LIMIT - 1] + "…"


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ("3 failed,\n\t212 passed\r\n", "3 failed, 212 passed"),
        ("\u202e3 failed\u2066, 212 passed\ufeff", "3 failed , 212 passed"),
        ("\x1b[31m3 failed\x1b[0m\x07", "[31m3 failed [0m"),
        ("\n \u200b\t", None),
    ],
    ids=["line-breaks", "bidi-and-bom", "controls", "nothing-visible"],
)
def test_a_result_is_stored_as_one_plain_line(
    user_client: TestClient, settings: Settings, result: str, expected: str | None
) -> None:
    event = _post(user_client, result=result)

    assert _stored(settings, event)[1] == expected


def test_a_long_result_cut_while_cleaning_is_still_checked_for_a_cut_secret(
    user_client: TestClient, settings: Settings
) -> None:
    # Mostly whitespace: the cleaned line is short, but the cut fell inside a token too short
    # to recognise on its own. Marked as cut, the tail check withholds it.
    event = _post(user_client, result="12 passed" + " " * 1180 + GITHUB_TOKEN)

    assert _stored(settings, event)[1] is None


@pytest.mark.parametrize("hook", ["PreToolUse", "UserPromptSubmit", "Stop", "Notification"])
def test_a_result_on_another_hook_is_dropped_and_the_event_kept(
    user_client: TestClient, settings: Settings, hook: str
) -> None:
    event = _post(user_client, hook_event_name=hook, result="12 passed in 1.84s")

    assert _stored(settings, event) == ("Bash: uv run pytest", None)


@pytest.mark.parametrize(
    "result",
    [
        f"export GITHUB_TOKEN={GITHUB_TOKEN}",
        f"Authorization: Bearer {'b2' * 15}",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        # Cut by the server inside a token too short to recognise on its own.
        "x " * 145 + "ghp_" + "a1" * 20,
    ],
    ids=["token", "bearer", "private-key", "cut-inside-a-token"],
)
def test_a_result_with_a_secret_is_dropped_and_the_event_kept(
    user_client: TestClient, settings: Settings, result: str
) -> None:
    event = _post(user_client, result=result)

    assert _stored(settings, event) == ("Bash: uv run pytest", None)


def test_a_result_that_cannot_be_scanned_is_dropped(
    user_client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(text: str, rules: Any = None) -> str:
        raise RuntimeError("scanner failure")

    monkeypatch.setattr(secret_scan, "redact", broken)
    event = _post(user_client, result="12 passed in 1.84s")

    assert _stored(settings, event)[1] is None


def test_the_panel_reads_the_result_on_both_routes(user_client: TestClient) -> None:
    _post(user_client, result="3 failed, 212 passed in 9.10s")
    _post(user_client, result=f"token={GITHUB_TOKEN}")

    detail = user_client.get("/api/sessions/session-1").json()
    page = user_client.get("/api/sessions/session-1/events").json()

    expected = [None, "3 failed, 212 passed in 9.10s"]  # newest first
    assert [e["result"] for e in detail["recent_events"]] == expected
    assert [e["result"] for e in page["events"]] == expected
    assert GITHUB_TOKEN not in str(detail) + str(page)
