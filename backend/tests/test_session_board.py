"""What the board list says about each session beyond its status: whether a reply would be
accepted, what a waiting session waits for, which machine it is on, and the live counts."""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sa_event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api import sessions as board
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.main import create_app
from beacon.models import Event
from tests.board_helpers import add_project, add_session, now, run_db
from tests.conftest import PASSWORD, live_stream, post_event


def seed_waiting(
    settings: Settings,
    session_id: str,
    hooks: Sequence[str],
    *,
    status: SessionStatus = SessionStatus.WAITING,
) -> None:
    """A session of project ``p1`` that reported ``hooks`` (oldest first), one a second apart."""
    add_session(settings, session_id, status=status, project_id="p1")

    async def go(db: AsyncSession) -> None:
        start = now() - timedelta(minutes=5)
        db.add_all(
            Event(
                event_id=f"{session_id}-{index:03d}",
                session_id=session_id,
                machine="mac-mini",
                tool="claude-code",
                hook_event_name=hook,
                status=status,
                message=hook,
                event_at=start + timedelta(seconds=index),
                received_at=start + timedelta(seconds=index),
            )
            for index, hook in enumerate(hooks)
        )

    run_db(settings, go)


# --- can_reply / reply_blocked on every list item ------------------------------------------


@pytest.mark.parametrize(
    ("tool", "directives", "can_reply", "blocked"),
    [
        pytest.param("claude-code", True, True, None, id="claude-code"),
        pytest.param("codex", True, False, "tool_unsupported", id="codex"),
        pytest.param("claude-code", False, False, "directives_off", id="directives-off"),
    ],
)
def test_every_list_item_says_whether_a_reply_would_be_accepted(
    settings: Settings, tool: str, directives: bool, can_reply: bool, blocked: str | None
) -> None:
    add_project(settings, "p1", "alpha")
    add_session(settings, "s1", tool=tool, project_id="p1", status=SessionStatus.WAITING)
    configured = settings.model_copy(update={"directives_enabled": directives})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})

        listed = client.get("/api/sessions").json()
        by_status = client.get("/api/sessions", params={"status": "waiting"}).json()
        detail = client.get("/api/sessions/s1").json()

    for item in (*listed, *by_status):
        assert (item["can_reply"], item["reply_blocked"]) == (can_reply, blocked)
    # The detail is the same computation, not a second opinion.
    assert (detail["can_reply"], detail["reply_blocked"]) == (can_reply, blocked)


def test_the_ack_answer_and_the_live_frame_carry_the_same_reply_fields(
    settings: Settings,
) -> None:
    configured = settings.model_copy(update={"directives_enabled": False})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        with live_stream(client) as next_message:
            post_event(client, hook_event_name="Notification", status="waiting")
            frame = next_message()["session"]
        acked = client.post(
            "/api/sessions/session-1/ack",
            json={"seen_event_received_at": frame["last_event_received_at"]},
        ).json()

    assert (frame["can_reply"], frame["reply_blocked"]) == (False, "directives_off")
    assert (acked["can_reply"], acked["reply_blocked"]) == (False, "directives_off")


# --- waiting_for ----------------------------------------------------------------------------


def test_the_list_and_the_detail_say_what_each_waiting_session_waits_for(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "alpha")
    seed_waiting(
        settings,
        "asks-permission",
        ["UserPromptSubmit", "PreToolUse", "PermissionRequest", "Notification"],
    )
    seed_waiting(settings, "wants-input", ["UserPromptSubmit", "Stop", "Notification"])
    seed_waiting(settings, "answered", ["PermissionRequest", "PostToolUse", "Notification"])
    seed_waiting(settings, "working", ["UserPromptSubmit"], status=SessionStatus.WORKING)

    listed = {s["session_id"]: s["waiting_for"] for s in user_client.get("/api/sessions").json()}
    detail = {sid: user_client.get(f"/api/sessions/{sid}").json()["waiting_for"] for sid in listed}

    expected = {
        "asks-permission": "permission",
        "wants-input": "input",
        "answered": "input",
        "working": None,
    }
    assert listed == expected
    assert detail == expected


def test_a_session_that_goes_on_working_stops_waiting_for_anything(
    user_client: TestClient,
) -> None:
    post_event(
        user_client, hook_event_name="PermissionRequest", status="waiting", message="Bash: ls"
    )
    assert user_client.get("/api/sessions").json()[0]["waiting_for"] == "permission"

    post_event(user_client, hook_event_name="PostToolUse", status="working", message="Bash: ls")

    assert user_client.get("/api/sessions").json()[0]["waiting_for"] is None


def test_the_live_frame_says_what_the_session_waits_for(user_client: TestClient) -> None:
    with live_stream(user_client) as next_message:
        post_event(
            user_client, hook_event_name="PermissionRequest", status="waiting", message="Bash: ls"
        )
        frame = next_message()["session"]

    assert frame["waiting_for"] == "permission"


def test_waiting_for_costs_one_event_query_however_many_sessions_wait(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "alpha")
    for index in range(6):
        seed_waiting(settings, f"w{index}", ["PermissionRequest", "Notification"])
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    sa_event.listen(Engine, "before_cursor_execute", record)
    try:
        user_client.get("/api/sessions")
    finally:
        sa_event.remove(Engine, "before_cursor_execute", record)

    assert len([s for s in statements if "FROM events" in s]) == 1


# --- ?machine= -------------------------------------------------------------------------------


def _seed_two_machines(settings: Settings) -> None:
    add_project(settings, "p1", "alpha")
    add_session(settings, "m1-working", machine="studio", project_id="p1")
    add_session(
        settings, "m1-waiting", machine="studio", project_id="p1", status=SessionStatus.WAITING
    )
    add_session(settings, "m2-working", machine="mac-mini", project_id="p1")
    # No project: the board hides it, whatever machine it is on.
    add_session(settings, "m1-orphan", machine="studio")


def _ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return sorted(s["session_id"] for s in response.json())


def test_the_list_filters_by_machine(user_client: TestClient, settings: Settings) -> None:
    _seed_two_machines(settings)

    assert _ids(user_client.get("/api/sessions", params={"machine": "studio"})) == [
        "m1-waiting",
        "m1-working",
    ]
    assert _ids(user_client.get("/api/sessions", params={"machine": "mac-mini"})) == ["m2-working"]


def test_the_machine_filter_combines_with_status_and_project(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_two_machines(settings)

    by_status = user_client.get("/api/sessions", params={"machine": "studio", "status": "waiting"})
    by_project = user_client.get("/api/sessions", params={"machine": "studio", "project": "alpha"})

    assert _ids(by_status) == ["m1-waiting"]
    assert _ids(by_project) == ["m1-waiting", "m1-working"]


def test_the_machine_filter_is_applied_before_the_cap(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "alpha")
    add_session(settings, "old", machine="quiet", project_id="p1", seen_ago=timedelta(days=1))
    # Newer sessions on another machine would push `old` out of the newest page.
    for index in range(3):
        add_session(settings, f"new{index}", machine="busy", project_id="p1")
    original = board.LIST_LIMIT
    board.LIST_LIMIT = 2
    try:
        assert _ids(user_client.get("/api/sessions", params={"machine": "quiet"})) == ["old"]
    finally:
        board.LIST_LIMIT = original


def test_an_unknown_machine_is_a_404_not_an_empty_list(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_two_machines(settings)

    response = user_client.get("/api/sessions", params={"machine": "studoi"})

    assert response.status_code == 404


def test_a_machine_without_linked_sessions_is_an_empty_list(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "alpha")
    add_session(settings, "orphan", machine="studio")

    assert _ids(user_client.get("/api/sessions", params={"machine": "studio"})) == []


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("", id="empty"),
        pytest.param("a" * 101, id="too-long"),
        pytest.param("../etc", id="slashes"),
        pytest.param("mac mini", id="a-space"),
        pytest.param("mac\x00mini", id="nul"),
        pytest.param("mäc", id="non-ascii"),
        pytest.param("-studio", id="leading-dash"),
    ],
)
def test_a_malformed_machine_name_is_422(user_client: TestClient, name: str) -> None:
    assert user_client.get("/api/sessions", params={"machine": name}).status_code == 422


def test_machine_counts_in_the_stats_equal_counting_the_filtered_list(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_two_machines(settings)

    stats = user_client.get("/api/sessions/stats").json()

    by_machine = {entry["machine"]: entry for entry in stats["by_machine"]}
    assert set(by_machine) == {"studio", "mac-mini"}  # the orphan's counts nowhere
    for name, entry in by_machine.items():
        listed = user_client.get("/api/sessions", params={"machine": name}).json()
        assert sum(entry["by_status"].values()) == len(listed)
        assert entry["alerting"] == sum(s["alerting"] for s in listed)
        assert entry["stale"] == sum(s["stale"] for s in listed)
    assert by_machine["studio"]["by_status"]["waiting"] == 1


# --- the stats frame -------------------------------------------------------------------------


def test_a_session_frame_is_followed_by_fresh_counts(user_client: TestClient) -> None:
    with live_stream(user_client, counts=True) as next_message:
        post_event(user_client, hook_event_name="Notification", status="waiting", message="ok?")
        first = next_message()
        second = next_message()

    assert (first["type"], second["type"]) == ("session", "session_stats")
    assert second["stats"] == user_client.get("/api/sessions/stats").json()
    assert second["stats"]["by_status"]["waiting"] == 1
    assert second["stats"]["alerting"] == 1


def test_a_burst_of_changes_sends_fewer_count_frames_than_changes(
    user_client: TestClient,
) -> None:
    with live_stream(user_client, counts=True) as next_message:
        for index in range(12):
            post_event(user_client, session_id=f"s{index}")
        frames = []
        while True:
            frame = next_message()
            frames.append(frame)
            if frame["type"] == "session_stats" and frame["stats"]["by_status"]["working"] == 12:
                break

    assert sum(f["type"] == "session" for f in frames) == 12
    # One run per batch, never one per change (and so never one per subscriber).
    assert sum(f["type"] == "session_stats" for f in frames) < 12
    # Yet the last frame is the final truth.
    assert frames[-1]["stats"]["by_status"]["working"] == 12
