"""``GET /api/ledger/quarantine`` names each quarantine's project without one
query per row."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event

from beacon.config import Settings
from tests.ledger_helpers import make_project


def test_listing_quarantines_takes_the_same_queries_for_one_or_three(
    user_client: TestClient, settings: Settings
) -> None:
    for slug in ("alpha", "beta"):
        make_project(settings, slug)
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    def quarantine(project: str | None, source_id: str) -> None:
        created = user_client.post(
            "/api/ledger/quarantine",
            json={"project": project, "source_kind": "session", "source_id": source_id},
        )
        assert created.status_code == 201, created.text

    def queries_for_list() -> tuple[int, list[str]]:
        statements.clear()
        listed = user_client.get("/api/ledger/quarantine")
        assert listed.status_code == 200
        return len(statements), sorted((q["project"] or "") for q in listed.json())

    engine = user_client.app.state.engine.sync_engine  # type: ignore[attr-defined]
    event.listen(engine, "before_cursor_execute", record)
    try:
        quarantine("alpha", "s-1")
        one, _ = queries_for_list()
        quarantine("beta", "s-2")
        quarantine(None, "s-3")
        three, projects = queries_for_list()
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert projects == ["", "alpha", "beta"]
    assert one == three
