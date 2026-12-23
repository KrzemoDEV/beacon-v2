"""The form a waiting omp session asks: stored with its Notification (redacted, whole or not
at all) and shown on the session's page until the session moves on."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon import secret_scan
from beacon.config import Settings
from beacon.domain.question import FORM_LIMIT
from tests.board_helpers import fetch
from tests.conftest import auth_for, make_event

# Synthetic: built from repeated characters, not a real credential.
GITHUB_TOKEN = "ghp_" + "a1" * 20
LONG = "a very long option " * 400


def _form(label: str = "Postgres", text: str = "Which store?") -> dict[str, Any]:
    return {
        "blocks": [
            {"kind": "text", "text": text, "pre": False},
            {
                "kind": "choice",
                "name": "store",
                "label": "Store",
                "answer": "one",
                "other": True,
                "options": [{"value": "pg", "label": label, "selected": True}],
            },
            {"kind": "input", "name": "why", "label": "Why?", "input": "textarea", "value": ""},
        ]
    }


def _post(client: TestClient, hook: str = "Notification", **overrides: Any) -> dict[str, Any]:
    status = "waiting" if hook == "Notification" else "working"
    event = make_event(hook_event_name=hook, status=status, tool="omp", **overrides)
    response = client.post("/events", json=event, headers=auth_for(event))
    assert response.status_code == 204, response.text
    return event


def _question(client: TestClient) -> Any:
    response = client.get("/api/sessions/session-1")
    assert response.status_code == 200, response.text
    return response.json()["question"]


def test_the_page_shows_the_form_whole_until_the_session_moves_on(user_client: TestClient) -> None:
    event = _post(user_client, question_form=_form(label=LONG))

    assert _question(user_client) == {"event_id": event["event_id"], **_form(label=LONG)}

    _post(user_client, "UserPromptSubmit", message="pg")
    assert _question(user_client) is None


def test_a_waiting_session_without_a_form_asks_nothing(user_client: TestClient) -> None:
    _post(user_client, question_form=_form())
    _post(user_client, message="Retrying after a provider error")

    assert _question(user_client) is None


@pytest.mark.parametrize(
    "form",
    [
        pytest.param(_form(text="x" * FORM_LIMIT), id="too-large"),
        pytest.param({"blocks": [{"kind": "slider"}]}, id="unknown-block"),
        pytest.param({"blocks": []}, id="empty"),
        pytest.param("Which store?", id="not-a-form"),
    ],
)
def test_a_form_beacon_cannot_keep_whole_is_left_out_and_the_event_kept(
    user_client: TestClient, settings: Settings, form: Any
) -> None:
    event = _post(user_client, question_form=form, message="Which store?")

    [row] = fetch(
        settings,
        "SELECT message, question_form FROM events WHERE event_id = :id",
        id=event["event_id"],
    )
    assert (row.message, row.question_form) == ("Which store?", None)
    assert _question(user_client) is None


def test_a_secret_in_the_form_is_redacted_before_it_is_stored(
    user_client: TestClient, settings: Settings
) -> None:
    event = _post(user_client, question_form=_form(label=f"use {GITHUB_TOKEN}"))

    [row] = fetch(
        settings, "SELECT question_form FROM events WHERE event_id = :id", id=event["event_id"]
    )
    stored = str(row.question_form)
    assert GITHUB_TOKEN not in stored
    assert secret_scan.redact(f"use {GITHUB_TOKEN}") in stored


def test_only_a_notification_carries_a_form(user_client: TestClient, settings: Settings) -> None:
    event = _post(user_client, "PreToolUse", question_form=_form())

    [row] = fetch(
        settings, "SELECT question_form FROM events WHERE event_id = :id", id=event["event_id"]
    )
    assert row.question_form is None
