"""The project KB card and Overwrite / Detach / Resume of a Beacon page."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.kb import poller, writer
from beacon.models import AuditEntry, KbWrite, Project
from tests.board_helpers import run_db
from tests.fakes.fake_kb import FakeKb
from tests.kb_helpers import seeded_kb, use_kb

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=3)
DIGEST = "projects/demo/80-Agents/digest"


@pytest.fixture
def fake() -> FakeKb:
    return seeded_kb()


@pytest.fixture
def kb_client(user_client: TestClient, fake: FakeKb, settings: Settings) -> TestClient:
    use_kb(user_client, fake.kb())
    response = user_client.post(
        "/api/projects", json={"slug": "demo", "name": "Demo", "kb_path": "projects/demo"}
    )
    assert response.status_code == 201, response.text
    cycle(settings, fake)
    return user_client


def cycle(settings: Settings, fake: FakeKb, now: datetime = NOW) -> None:
    """One poll and one writer run, as the worker would do them."""

    async def go(db: AsyncSession) -> None:
        kb = fake.kb()
        await poller.poll(db, kb, now=now)
        await writer.run(db, kb, now=now, zone=ZoneInfo("UTC"), settings=settings)

    run_db(settings, go)


def card(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/projects/demo/kb")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def digest_row(client: TestClient) -> dict[str, Any]:
    rows = [row for row in card(client)["owned"] if row["path"] == DIGEST]
    assert len(rows) == 1
    return rows[0]


def test_the_card(kb_client: TestClient) -> None:
    body = card(kb_client)
    assert body["kb_path"] == "projects/demo"
    assert (body["enabled"], body["writes_enabled"]) == (True, True)
    assert [a["adr_number"] for a in body["adrs"]] == [2, 1]
    assert [p["path"] for p in body["canonical"]] == [
        "projects/demo/00-Canonical/architecture",
        "projects/demo/index",
    ]
    assert digest_row(kb_client)["state"] == "ok"
    assert body["adr_requests"] == []
    assert body["last_poll_at"] is not None


def test_overwrite_after_a_human_edit(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    fake.human_edit(DIGEST, "# Mine now\n")
    cycle(settings, fake)
    row = digest_row(kb_client)
    assert row["state"] == "conflict" and row["last_error"] == "edited outside Beacon"
    assert fake.text(DIGEST) == "# Mine now\n"

    response = kb_client.post(f"/api/kb/writes/{row['id']}/resolve", json={"action": "overwrite"})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "ok"
    text = fake.text(DIGEST)
    assert text is not None and "generated-by: beacon" in text

    async def resolutions(db: AsyncSession) -> list[tuple[str, str | None, str]]:
        rows = await db.scalars(select(AuditEntry).where(AuditEntry.action == "kb.resolve"))
        return [(r.actor_kind, r.target, r.outcome) for r in rows]

    assert run_db(settings, resolutions) == [("human", DIGEST, "ok")]
    # Overwriting again makes no sense: the page is fine now.
    again = kb_client.post(f"/api/kb/writes/{row['id']}/resolve", json={"action": "overwrite"})
    assert again.status_code == 409
    assert again.json()["code"] == "wrong_write_state"


def test_detach_then_resume(kb_client: TestClient, fake: FakeKb, settings: Settings) -> None:
    fake.human_edit(DIGEST, "# Mine now\n")
    cycle(settings, fake)
    write_id = digest_row(kb_client)["id"]

    detached = kb_client.post(f"/api/kb/writes/{write_id}/resolve", json={"action": "detach"})
    assert detached.json()["state"] == "detached"
    cycle(settings, fake)
    assert fake.text(DIGEST) == "# Mine now\n"  # never touched again
    assert digest_row(kb_client)["state"] == "detached"

    resumed = kb_client.post(f"/api/kb/writes/{write_id}/resolve", json={"action": "resume"})
    assert resumed.json()["state"] == "ok"
    assert fake.text(DIGEST) == "# Mine now\n"  # resume writes on the next cycle
    cycle(settings, fake)
    text = fake.text(DIGEST)
    assert text is not None and "generated-by: beacon" in text


def test_a_second_edit_after_resolving_is_a_new_conflict(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    fake.human_edit(DIGEST, "# Mine now\n")
    cycle(settings, fake)
    write_id = digest_row(kb_client)["id"]
    kb_client.post(f"/api/kb/writes/{write_id}/resolve", json={"action": "detach"})
    kb_client.post(f"/api/kb/writes/{write_id}/resolve", json={"action": "resume"})
    fake.human_edit(DIGEST, "# Edited again\n")
    cycle(settings, fake)
    assert digest_row(kb_client)["state"] == "conflict"
    assert fake.text(DIGEST) == "# Edited again\n"


def test_refusals(kb_client: TestClient, fake: FakeKb) -> None:
    write_id = digest_row(kb_client)["id"]
    url = f"/api/kb/writes/{write_id}/resolve"
    wrong_state = kb_client.post(url, json={"action": "resume"})  # state ok
    assert (wrong_state.status_code, wrong_state.json()["code"]) == (409, "wrong_write_state")
    assert kb_client.post(url, json={"action": "delete"}).status_code == 422
    assert (
        kb_client.post("/api/kb/writes/999999/resolve", json={"action": "detach"}).status_code
        == 404
    )
    # Read-only KB: detaching still works (no KB traffic), overwriting does not.
    use_kb(kb_client, fake.kb(writable=False))
    assert kb_client.post(url, json={"action": "detach"}).status_code == 200
    writes_off = kb_client.post(url, json={"action": "overwrite"})
    assert (writes_off.status_code, writes_off.json()["code"]) == (409, "kb_writes_off")
    # KB off: nothing.
    use_kb(kb_client, None)
    kb_off = kb_client.post(url, json={"action": "resume"})
    assert (kb_off.status_code, kb_off.json()["code"]) == (409, "kb_off")
    assert card(kb_client)["enabled"] is False


def test_the_card_needs_login_and_a_project(client: TestClient) -> None:
    assert client.get("/api/projects/demo/kb").status_code == 401
    assert client.post("/api/kb/writes/1/resolve", json={"action": "detach"}).status_code == 401


def _at(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def test_a_page_edited_by_someone_else_says_when(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    row = digest_row(kb_client)
    assert (row["conflict_reason"], row["edited_at"]) == (None, None)
    assert _at(row["state_changed_at"]) == NOW  # the page was created

    stamp = fake.human_edit(DIGEST, "# Mine now\n")
    cycle(settings, fake, LATER)
    row = digest_row(kb_client)
    assert (row["state"], row["conflict_reason"]) == ("conflict", "edited")
    # The KB's lastModified of the edit (milliseconds), not when Beacon noticed.
    assert _at(row["edited_at"]) == datetime.fromtimestamp(stamp / 1000, UTC)
    assert _at(row["state_changed_at"]) == LATER
    assert _at(row["written_at"]) == NOW


def test_an_edit_the_poller_has_not_seen_yet_has_no_edit_time(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    """The writer can find the edit before the poller does; until the poller
    lists the page, the only stored time is Beacon's own write."""
    cycle(settings, fake)  # the poller now knows the page as Beacon wrote it
    fake.human_edit(DIGEST, "# Mine now\n")

    async def write_only(db: AsyncSession) -> None:
        await writer.run(db, fake.kb(), now=LATER, zone=ZoneInfo("UTC"), settings=settings)

    run_db(settings, write_only)
    row = digest_row(kb_client)
    assert (row["state"], row["conflict_reason"], row["edited_at"]) == (
        "conflict",
        "edited",
        None,
    )
    cycle(settings, fake, LATER)
    assert digest_row(kb_client)["edited_at"] is not None


def test_a_page_deleted_by_someone_else(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    fake.delete_page(DIGEST)
    cycle(settings, fake, LATER)
    row = digest_row(kb_client)
    assert (row["state"], row["conflict_reason"], row["edited_at"]) == (
        "conflict",
        "deleted",
        None,
    )
    assert _at(row["state_changed_at"]) == LATER


def test_detach_and_resume_say_when(
    kb_client: TestClient, fake: FakeKb, settings: Settings
) -> None:
    fake.human_edit(DIGEST, "# Mine now\n")
    cycle(settings, fake, LATER)
    url = f"/api/kb/writes/{digest_row(kb_client)['id']}/resolve"

    before = datetime.now(UTC)
    detached = kb_client.post(url, json={"action": "detach"}).json()
    assert (detached["state"], detached["conflict_reason"]) == ("detached", None)
    detached_at = _at(detached["state_changed_at"])
    assert detached_at is not None and detached_at >= before
    # The writer leaves a detached page alone, and its time with it.
    cycle(settings, fake, LATER + timedelta(minutes=5))
    assert _at(digest_row(kb_client)["state_changed_at"]) == detached_at

    before = datetime.now(UTC)
    resumed = kb_client.post(url, json={"action": "resume"}).json()
    resumed_at = _at(resumed["state_changed_at"])
    assert resumed["state"] == "ok"
    assert resumed_at is not None and resumed_at >= before


def test_the_card_counts_every_owned_page(kb_client: TestClient, settings: Settings) -> None:
    async def old_logs(db: AsyncSession) -> None:
        project_id = await db.scalar(select(Project.project_id).where(Project.slug == "demo"))
        assert project_id is not None
        for n in range(1, 13):
            db.add(
                KbWrite(
                    path=f"projects/demo/80-Agents/log/2026-10-{n:02d}",
                    project_id=project_id,
                    kind="daily_log",
                    day=date(2026, 10, n),
                    state="frozen",
                )
            )

    run_db(settings, old_logs)
    body = card(kb_client)
    assert len(body["owned"]) == 10  # the digest and the newest logs only
    assert body["owned_total"] == 13
