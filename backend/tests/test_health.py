import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from beacon.api import health
from beacon.config import Settings
from beacon.main import create_app


def test_health_reports_ok_when_database_answers(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["version"]


def test_health_is_503_when_database_is_unreachable() -> None:
    # Port 1 on localhost: nothing listens there, so the connection is refused
    # immediately instead of waiting for the timeout.
    settings = Settings(
        database_url="postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none",
        db_health_timeout_seconds=1.0,
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"


def test_health_shows_the_server_default_staleness_threshold(settings: Settings) -> None:
    """The panel shows it next to a project's own setting ("default 900 s")."""
    custom = settings.model_copy(update={"stale_after_seconds": 1200})
    with TestClient(create_app(custom)) as client:
        response = client.get("/api/health")

    assert response.json()["stale_after_seconds"] == 1200


def test_a_heartbeat_that_cannot_be_read_is_logged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The database answers but the heartbeat query fails (a schema bug):
    the page still says "never seen", and the log says why."""
    monkeypatch.setattr(health, "text", lambda _: text("SELECT seen_at FROM no_such_table"))
    with caplog.at_level(logging.ERROR, logger="beacon.api.health"):
        response = client.get("/api/health")

    assert response.json()["worker_seen_at"] is None
    assert any(r.exc_info and "no_such_table" in str(r.exc_info[1]) for r in caplog.records)
