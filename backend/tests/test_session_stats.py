"""True session counts: ``GET /api/sessions/stats`` and ``?status=`` on the list."""

from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.sessions import LIST_LIMIT
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.models import AgentSession
from tests.board_helpers import add_project, now, run_db

MINUTE = timedelta(minutes=1)
STATUSES = [status.value for status in SessionStatus]


def seed(
    settings: Settings,
    session_id: str,
    status: SessionStatus,
    *,
    project_id: str | None,
    seen_ago: timedelta = timedelta(0),
    acked_ago: timedelta | None = None,
) -> None:
    seed_many(
        settings,
        [(session_id, status, project_id, seen_ago, acked_ago)],
    )


def seed_many(
    settings: Settings,
    rows: list[tuple[str, SessionStatus, str | None, timedelta, timedelta | None]],
) -> None:
    """Insert sessions in one transaction (hundreds of single-row helpers would be slow)."""

    async def go(db: AsyncSession) -> None:
        at = now()
        db.add_all(
            AgentSession(
                session_id=session_id,
                machine="mac-mini",
                tool="claude-code",
                status=status,
                first_seen_at=at - seen_ago,
                last_event_at=at - seen_ago,
                last_event_received_at=at - seen_ago,
                news_at=at - seen_ago,
                acked_at=None if acked_ago is None else at - acked_ago,
                project_id=project_id,
            )
            for session_id, status, project_id, seen_ago, acked_ago in rows
        )

    run_db(settings, go)


def _count_list(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """What the stats endpoint must say about this list, counted the slow way."""
    by_status = Counter(s["status"] for s in sessions)
    alerting = [s for s in sessions if s["alerting"]]
    return {
        "by_status": {name: by_status[name] for name in STATUSES},
        "stale": sum(s["stale"] for s in sessions),
        "alerting": len(alerting),
        "oldest_alert_at": min((s["last_event_received_at"] for s in alerting), default=None),
    }


def _seed_small_world(settings: Settings) -> None:
    add_project(settings, "p1", "alpha")
    # A short threshold: five minutes of silence is stale in this project only.
    add_project(settings, "p2", "beta", stale_after_seconds=300)
    seed(settings, "a-working", SessionStatus.WORKING, project_id="p1")
    seed(settings, "a-working-quiet", SessionStatus.WORKING, project_id="p1", seen_ago=20 * MINUTE)
    # Just as quiet, but these wait for a prompt: silence is normal.
    seed(settings, "a-idle-quiet", SessionStatus.IDLE, project_id="p1", seen_ago=20 * MINUTE)
    seed(settings, "a-ready-quiet", SessionStatus.READY, project_id="p1", seen_ago=30 * MINUTE)
    seed(settings, "a-waiting", SessionStatus.WAITING, project_id="p1", seen_ago=3 * MINUTE)
    seed(settings, "b-waiting-old", SessionStatus.WAITING, project_id="p2", seen_ago=10 * MINUTE)
    seed(settings, "b-error", SessionStatus.ERROR, project_id="p2", seen_ago=MINUTE)
    seed(settings, "b-done", SessionStatus.DONE, project_id="p2", seen_ago=500 * MINUTE)
    # Acknowledged after its last event: no longer alerting.
    seed(
        settings,
        "b-error-acked",
        SessionStatus.ERROR,
        project_id="p2",
        seen_ago=2 * MINUTE,
        acked_ago=MINUTE,
    )
    # No project: the list hides it, so the stats must too.
    seed(settings, "orphan", SessionStatus.WORKING, project_id=None)


def test_stats_require_login(client: TestClient) -> None:
    assert client.get("/api/sessions/stats").status_code == 401


def test_stats_equal_counting_the_unfiltered_list(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_small_world(settings)

    stats = user_client.get("/api/sessions/stats").json()
    listed = user_client.get("/api/sessions").json()

    assert {key: stats[key] for key in ("by_status", "stale", "alerting", "oldest_alert_at")} == (
        _count_list(listed)
    )
    # Not vacuous: the world has every kind of session the rules tell apart.
    assert stats["by_status"] == {
        "working": 2,
        "ready": 1,
        "idle": 1,
        "waiting": 2,
        "error": 2,
        "done": 1,
    }
    assert stats["stale"] == 2  # a-working-quiet (default threshold), b-waiting-old (p2's own)
    assert stats["alerting"] == 4  # a-ready-quiet, a-waiting, b-waiting-old, b-error


def test_stale_uses_each_projects_threshold(user_client: TestClient, settings: Settings) -> None:
    _seed_small_world(settings)

    stats = user_client.get("/api/sessions/stats").json()
    by_project = {entry["project_id"]: entry for entry in stats["by_project"]}

    # p1 uses the server default (15 min): only the 20-minute-quiet working session is stale.
    assert by_project["p1"]["stale"] == 1
    # p2's own 5-minute threshold: the 10-minute-old waiting session; a done session never is.
    assert by_project["p2"]["stale"] == 1
    assert by_project["p2"]["by_status"] == {
        "working": 0,
        "ready": 0,
        "idle": 0,
        "waiting": 1,
        "error": 2,
        "done": 1,
    }
    assert set(by_project) == {"p1", "p2"}


def test_oldest_alert_is_the_longest_unanswered_session(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_small_world(settings)

    stats = user_client.get("/api/sessions/stats").json()
    listed = {s["session_id"]: s for s in user_client.get("/api/sessions").json()}

    # A finished prompt counts; b-done is older, but a human closed it.
    assert stats["oldest_alert_at"] == listed["a-ready-quiet"]["last_event_received_at"]


def test_stats_of_an_empty_board(user_client: TestClient) -> None:
    stats = user_client.get("/api/sessions/stats").json()

    assert stats == {
        "by_status": {name: 0 for name in STATUSES},
        "stale": 0,
        "alerting": 0,
        "oldest_alert_at": None,
        "by_project": [],
        "by_machine": [],
    }


def test_stats_count_past_the_list_cap(user_client: TestClient, settings: Settings) -> None:
    add_project(settings, "p1", "alpha")
    extra = 15
    # The newest LIST_LIMIT sessions are working; the older ones have finished their
    # prompt, so the list (newest first, capped) never shows one of those.
    seed_many(
        settings,
        [
            (f"w{i}", SessionStatus.WORKING, "p1", timedelta(seconds=i), None)
            for i in range(LIST_LIMIT)
        ]
        + [
            (f"r{i}", SessionStatus.READY, "p1", timedelta(hours=1, seconds=i), None)
            for i in range(extra)
        ],
    )

    stats = user_client.get("/api/sessions/stats").json()
    listed = user_client.get("/api/sessions").json()

    assert len(listed) == LIST_LIMIT
    assert stats["by_status"]["working"] == LIST_LIMIT
    assert stats["by_status"]["ready"] == extra
    assert stats["alerting"] == extra
    assert stats["by_project"][0]["by_status"]["ready"] == extra


def test_the_status_filter_reaches_past_the_list_cap(
    user_client: TestClient, settings: Settings
) -> None:
    add_project(settings, "p1", "alpha")
    seed_many(
        settings,
        [
            (f"w{i}", SessionStatus.WORKING, "p1", timedelta(seconds=i), None)
            for i in range(LIST_LIMIT)
        ]
        + [
            (f"d{i}", SessionStatus.DONE, "p1", timedelta(hours=1, seconds=i), None)
            for i in range(3)
        ],
    )

    done = user_client.get("/api/sessions", params={"status": "done"}).json()

    assert sorted(s["session_id"] for s in done) == ["d0", "d1", "d2"]
    assert {s["status"] for s in done} == {"done"}


def test_the_status_filter_combines_with_the_project_filter(
    user_client: TestClient, settings: Settings
) -> None:
    _seed_small_world(settings)

    response = user_client.get("/api/sessions", params={"status": "error", "project": "beta"})

    assert sorted(s["session_id"] for s in response.json()) == ["b-error", "b-error-acked"]


@pytest.mark.parametrize("bad", ["sleeping", "", "WORKING"])
def test_an_unknown_status_is_422(user_client: TestClient, bad: str) -> None:
    assert user_client.get("/api/sessions", params={"status": bad}).status_code == 422
