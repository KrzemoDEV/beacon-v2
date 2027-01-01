"""A session's event history, its turn numbers and counts, and whether it can be answered."""

import base64
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sa_event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.sessions import TURNS_ROW_CAP
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.main import create_app
from beacon.models import AgentSession, Event
from tests.board_helpers import now, run_db
from tests.conftest import PASSWORD
from tests.message_helpers import omp_answer_notice

PROMPT = "UserPromptSubmit"
TOOL = "PreToolUse"
# A step of `seed_events`: the prompt hook with the notice of an answer from the panel.
ANSWERED = "answered"


def seed_session(settings: Settings, session_id: str = "s1", *, tool: str = "claude-code") -> None:
    async def go(db: AsyncSession) -> None:
        at = now()
        db.add(
            AgentSession(
                session_id=session_id,
                machine="mac-mini",
                tool=tool,
                status=SessionStatus.WORKING,
                first_seen_at=at,
                last_event_at=at,
                last_event_received_at=at,
                news_at=at,
            )
        )

    run_db(settings, go)


def seed_events(
    settings: Settings,
    steps: list[tuple[str, datetime]],
    session_id: str = "s1",
) -> list[str]:
    """Insert one event per ``(hook, received_at)`` step; returns the ids.
    Ids ascend with the step number, so (received_at, id) is a strict order."""
    ids = [f"e{index:05d}" for index in range(len(steps))]

    async def go(db: AsyncSession) -> None:
        db.add_all(
            Event(
                event_id=event_id,
                session_id=session_id,
                machine="mac-mini",
                tool="claude-code",
                hook_event_name=PROMPT if hook == ANSWERED else hook,
                status=SessionStatus.WORKING,
                message=omp_answer_notice() if hook == ANSWERED else f"{hook} {event_id}",
                event_at=received_at,
                received_at=received_at,
            )
            for event_id, (hook, received_at) in zip(ids, steps, strict=True)
        )

    run_db(settings, go)
    return ids


def spread(hooks: list[str], *, per_second: int = 1) -> list[tuple[str, datetime]]:
    """``hooks`` oldest first; ``per_second`` events share each received_at."""
    start = now() - timedelta(hours=1)
    return [(hook, start + timedelta(seconds=i // per_second)) for i, hook in enumerate(hooks)]


def events_of(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/api/sessions/s1/events", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def ids_of(page: dict[str, Any]) -> list[str]:
    return [event["event_id"] for event in page["events"]]


def test_the_history_requires_login(client: TestClient) -> None:
    assert client.get("/api/sessions/s1/events").status_code == 401


def test_the_history_of_an_unknown_session_is_404(user_client: TestClient) -> None:
    assert user_client.get("/api/sessions/nope/events").status_code == 404


@pytest.mark.parametrize("limit", [0, 201, -1])
def test_limit_outside_1_to_200_is_422(user_client: TestClient, limit: int) -> None:
    response = user_client.get("/api/sessions/s1/events", params={"limit": limit})
    assert response.status_code == 422


def test_turns_below_one_is_422(user_client: TestClient) -> None:
    assert user_client.get("/api/sessions/s1/events", params={"turns": 0}).status_code == 422


@pytest.mark.parametrize(
    "cursor",
    [
        pytest.param("not base64 at all!", id="not-base64"),
        pytest.param(base64.urlsafe_b64encode(b"no separator").decode(), id="no-separator"),
        pytest.param(base64.urlsafe_b64encode(b"yesterday|e1").decode(), id="bad-timestamp"),
        pytest.param(base64.urlsafe_b64encode(b"2026-01-01T00:00:00|e1").decode(), id="naive-time"),
        pytest.param(base64.urlsafe_b64encode(b"\xff\xfe|e1").decode(), id="not-utf8"),
        pytest.param("", id="empty"),
        pytest.param(
            base64.urlsafe_b64encode(b"2026-01-01T00:00:00+00:00|a\x00b").decode(), id="nul-id"
        ),
        # Valid ISO times whose UTC equivalent is outside datetime's range.
        pytest.param(
            base64.urlsafe_b64encode(b"0001-01-01T00:00:00+14:00|x").decode(), id="before-year-1"
        ),
        pytest.param(
            base64.urlsafe_b64encode(b"9999-12-31T23:59:59-14:00|x").decode(), id="after-year-9999"
        ),
    ],
)
def test_a_malformed_cursor_is_422(
    user_client: TestClient, settings: Settings, cursor: str
) -> None:
    seed_session(settings)

    response = user_client.get("/api/sessions/s1/events", params={"before": cursor})

    assert response.status_code == 422


def test_paging_covers_every_event_once_even_with_equal_timestamps(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    # Three events share each timestamp, so a page boundary often falls between
    # two events with the same received_at: the cursor must tell them apart.
    ids = seed_events(settings, spread([TOOL] * 450, per_second=3))

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 200 if cursor is None else 77}
        if cursor is not None:
            params["before"] = cursor
        page = events_of(user_client, **params)
        seen += ids_of(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == list(reversed(ids))


def test_the_last_page_has_no_cursor_and_an_exact_fit_has_none_either(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([TOOL] * 5))

    page = events_of(user_client, limit=5)

    assert len(page["events"]) == 5
    assert page["next_cursor"] is None


def test_the_default_page_is_100_newest_first(user_client: TestClient, settings: Settings) -> None:
    seed_session(settings)
    ids = seed_events(settings, spread([TOOL] * 130))

    page = events_of(user_client)

    assert ids_of(page) == list(reversed(ids))[:100]
    assert page["next_cursor"] is not None


def test_turns_returns_the_whole_open_turn_however_long(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    # An old turn of 4 events, then the open turn: a prompt and 120 tool events,
    # more than the detail's 50 and the default page's 100.
    ids = seed_events(settings, spread([PROMPT] + [TOOL] * 3 + [PROMPT] + [TOOL] * 120))

    page = events_of(user_client, turns=1)

    assert ids_of(page) == list(reversed(ids))[:121]
    assert page["events"][-1]["hook_event_name"] == PROMPT
    # The old turn is still there, behind the cursor.
    older = events_of(user_client, turns=1, before=page["next_cursor"])
    assert ids_of(older) == list(reversed(ids))[121:]
    assert older["next_cursor"] is None


def test_turns_reaches_back_across_turns_and_stops_at_the_nth_prompt(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    hooks = ["SessionStart", PROMPT, TOOL, PROMPT, TOOL, TOOL, PROMPT, TOOL]
    ids = seed_events(settings, spread(hooks))

    page = events_of(user_client, turns=2)

    # Back to and including the 2nd most recent prompt (index 3).
    assert ids_of(page) == list(reversed(ids))[: len(hooks) - 3]
    assert page["next_cursor"] is not None


def test_more_turns_than_the_session_has_returns_everything(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    ids = seed_events(settings, spread(["SessionStart", PROMPT, TOOL]))

    page = events_of(user_client, turns=9)

    assert ids_of(page) == list(reversed(ids))
    assert page["next_cursor"] is None


def test_a_turn_longer_than_the_row_cap_is_cut_and_can_be_continued(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    total = TURNS_ROW_CAP + 10
    ids = seed_events(settings, spread([PROMPT] + [TOOL] * (total - 1)))

    first = events_of(user_client, turns=1)
    rest = events_of(user_client, before=first["next_cursor"])

    assert len(first["events"]) == TURNS_ROW_CAP
    assert ids_of(first) + ids_of(rest) == list(reversed(ids))
    assert rest["next_cursor"] is None


def test_prompts_carry_their_absolute_turn_number(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    hooks = ["SessionStart", PROMPT, TOOL, TOOL, PROMPT, TOOL, PROMPT, TOOL, TOOL, PROMPT]
    seed_events(settings, spread(hooks))

    # A page that does not reach back to the first prompt: the numbers stay absolute.
    page = events_of(user_client, turns=2)

    assert [(e["hook_event_name"], e["turn_index"]) for e in page["events"]] == [
        (PROMPT, 4),
        (TOOL, None),
        (TOOL, None),
        (PROMPT, 3),
    ]
    whole = events_of(user_client)
    assert [e["turn_index"] for e in whole["events"] if e["hook_event_name"] == PROMPT] == [
        4,
        3,
        2,
        1,
    ]


def test_turn_numbers_follow_the_cursor_order_for_equal_timestamps(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([PROMPT, PROMPT, PROMPT], per_second=3))

    page = events_of(user_client, limit=1)

    assert [e["turn_index"] for e in page["events"]] == [3]


def test_the_detail_counts_events_and_turns_beyond_its_recent_window(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([PROMPT] + [TOOL] * 70 + [PROMPT] + [TOOL] * 9))

    detail = user_client.get("/api/sessions/s1").json()

    assert detail["event_count"] == 81
    assert detail["turn_count"] == 2
    assert len(detail["recent_events"]) == 50


def test_a_question_answered_from_the_panel_stays_in_the_turn_that_asked(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([PROMPT, TOOL, PROMPT, TOOL, ANSWERED, TOOL]))

    detail = user_client.get("/api/sessions/s1").json()
    page = events_of(user_client, turns=1)

    assert detail["turn_count"] == 2
    # The newest turn comes whole: back to its prompt, not to the notice.
    assert [(e["hook_event_name"], e["turn_index"]) for e in page["events"]] == [
        (TOOL, None),
        (PROMPT, None),
        (TOOL, None),
        (PROMPT, 2),
    ]
    # A page that starts after the notice does not count it either.
    assert (
        events_of(user_client, limit=1, before=page["next_cursor"])["events"][0]["hook_event_name"]
        == TOOL
    )


def test_the_detail_numbers_the_prompts_in_its_recent_events(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([PROMPT, TOOL, PROMPT, TOOL]))

    detail = user_client.get("/api/sessions/s1").json()

    prompts = [e["turn_index"] for e in detail["recent_events"] if e["hook_event_name"] == PROMPT]
    assert prompts == [2, 1]


def test_the_history_never_loads_the_large_event_columns(
    user_client: TestClient, settings: Settings
) -> None:
    seed_session(settings)
    seed_events(settings, spread([PROMPT, TOOL]))
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    # Engine (the class) hears every engine, including the app's own.
    sa_event.listen(Engine, "before_cursor_execute", record)
    try:
        user_client.get("/api/sessions/s1/events")
        user_client.get("/api/sessions/s1")
    finally:
        sa_event.remove(Engine, "before_cursor_execute", record)

    selects = [s for s in statements if "FROM events" in s]
    assert selects, "no event query was seen"
    assert not any("events.tmux" in s or "events.transcript" in s for s in selects)


def test_a_session_without_events_counts_zero(user_client: TestClient, settings: Settings) -> None:
    seed_session(settings)

    detail = user_client.get("/api/sessions/s1").json()

    assert (detail["event_count"], detail["turn_count"]) == (0, 0)
    assert events_of(user_client) == {"events": [], "next_cursor": None}


# --- Can the session be answered? -------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "directives", "can_reply", "blocked"),
    [
        pytest.param("claude-code", True, True, None, id="claude-code"),
        pytest.param("omp", True, True, None, id="omp"),
        pytest.param("codex", True, False, "tool_unsupported", id="codex"),
        pytest.param("claude-code", False, False, "directives_off", id="directives-off"),
        pytest.param("codex", False, False, "tool_unsupported", id="codex-and-directives-off"),
    ],
)
def test_can_reply_predicts_what_sending_does(
    settings: Settings, tool: str, directives: bool, can_reply: bool, blocked: str | None
) -> None:
    seed_session(settings, tool=tool)
    configured = settings.model_copy(update={"directives_enabled": directives})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})

        detail = client.get("/api/sessions/s1").json()
        sent = client.post("/api/sessions/s1/messages", json={"text": "carry on"})

    assert (detail["can_reply"], detail["reply_blocked"]) == (can_reply, blocked)
    # The same rule that refuses the reply: the refusal carries the same code.
    if blocked is None:
        assert sent.status_code == 201
    else:
        assert (sent.status_code, sent.json()["code"]) == (409, blocked)
