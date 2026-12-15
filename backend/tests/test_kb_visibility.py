"""What a decision's visibility means for the data derived from it: the entry
written when its ADR page is retired in the KB, and the compacted ledger view.
A session must learn nothing of a `private` decision from either."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.kb import poller
from beacon.ledger import queries
from beacon.models import KbAdrRequest, LedgerCurrent, Project
from tests.board_helpers import run_db
from tests.kb_helpers import seeded_kb
from tests.ledger_helpers import body, login, s_headers, world
from tests.test_kb_adr import propose_and_accept, run

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
HUMAN_PAGE = "projects/demo/30-Decisions/ADR-001-use-postgres"


def link(settings: Settings) -> str:
    async def go(db: AsyncSession) -> str:
        project = (await db.scalars(select(Project).where(Project.slug == "demo"))).one()
        project.kb_path = "projects/demo"
        return project.project_id

    return run_db(settings, go)


class Adrs:
    """The demo project linked to its KB space, with one shared decision whose
    ADR page Beacon wrote to the (fake) KB, and the pages indexed."""

    def __init__(self, settings: Settings, client: TestClient) -> None:
        self.settings = settings
        self.fake = seeded_kb()
        world(client)
        self.project_id = link(settings)
        self.index()  # the human-written pages
        propose_and_accept(settings, self.project_id, "shared", subject="db/shared")
        [request] = self.requests()
        run(settings, self.fake.kb(), request.id)
        self.index()
        [request] = self.requests()
        assert request.kb_ref is not None
        self.shared_page: str = request.kb_ref

    def requests(self) -> list[KbAdrRequest]:
        async def go(db: AsyncSession) -> list[KbAdrRequest]:
            return list(await db.scalars(select(KbAdrRequest).order_by(KbAdrRequest.id)))

        return run_db(self.settings, go)

    def index(self) -> poller.PollReport:
        async def go(db: AsyncSession) -> poller.PollReport:
            return await poller.poll(db, self.fake.kb(writable=False), now=NOW)

        return run_db(self.settings, go)


@pytest.fixture
def adrs(settings: Settings, client: TestClient) -> Adrs:
    return Adrs(settings, client)


# --- the entry written when an ADR is retired in the KB ------------------------------


def _decisions(settings: Settings, project_id: str) -> list[queries.Entry]:
    async def go(db: AsyncSession) -> list[queries.Entry]:
        return await queries.tail(
            db,
            project_id,
            now=NOW,
            include_private=True,
            types=["decision"],
            include_hidden=True,
        )

    return [e for e in run_db(settings, go) if e.source == poller.KB_SOURCE]


def _retire(adrs: Adrs, page: str) -> None:
    adrs.fake.human_edit(page, "---\nstatus: superseded\n---\n# ADR: retired\n")
    assert adrs.index().transitions == [(page, "accepted", "superseded")]


def test_retiring_a_shared_adr_writes_a_shared_entry(adrs: Adrs) -> None:
    _retire(adrs, adrs.shared_page)

    [entry] = _decisions(adrs.settings, adrs.project_id)

    assert entry.visibility == "shared"
    assert entry.subject == "db/shared"


def test_retiring_a_page_a_human_wrote_writes_a_shared_entry(adrs: Adrs) -> None:
    _retire(adrs, HUMAN_PAGE)

    [entry] = _decisions(adrs.settings, adrs.project_id)

    assert entry.visibility == "shared"


# --- the compacted view ------------------------------------------------------------


def _post(client: TestClient, token: str, **fields: Any) -> dict[str, Any]:
    response = client.post("/api/ledger/entries", json=body(**fields), headers=s_headers(token))
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    return entry


def _two_decisions(client: TestClient) -> str:
    """One shared and one private decision, written by session `s-1`; returns
    the machine token."""
    token = world(client)
    _post(client, token, type="decision", subject="db/shared", summary="open decision")
    _post(
        client,
        token,
        type="decision",
        subject="db/internal",
        summary="internal decision",
        visibility="private",
    )
    return token


def _current(client: TestClient, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    response = client.get("/api/projects/demo/ledger/current", headers=headers)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()
    return items


def test_current_leaves_out_private_subjects_for_a_session(client: TestClient) -> None:
    token = _two_decisions(client)

    as_session = _current(client, s_headers(token))
    login(client)
    as_panel = _current(client)

    assert [i["subject"] for i in as_session] == ["db/shared"]
    assert "internal" not in json.dumps(as_session)
    assert [i["subject"] for i in as_panel] == ["db/internal", "db/shared"]


def test_current_blanks_the_kb_page_of_a_private_decision(
    settings: Settings, client: TestClient
) -> None:
    token = _two_decisions(client)

    async def point_at_pages(db: AsyncSession) -> None:
        project_id = (await db.scalars(select(Project.project_id))).one()
        for subject in ("db/shared", "db/internal"):
            row = await db.get_one(LedgerCurrent, (project_id, subject))
            row.kb_ref = f"projects/demo/30-Decisions/ADR-9-{subject.split('/')[1]}"
            row.accepted_seq = row.latest_seq
            row.accepted_entry_id = "x"

    run_db(settings, point_at_pages)

    assert {i["subject"]: i["kb_ref"] for i in _current(client, s_headers(token))} == {
        "db/shared": "projects/demo/30-Decisions/ADR-9-shared"
    }
    login(client)
    assert {i["subject"]: i["kb_ref"] for i in _current(client)} == {
        "db/internal": "projects/demo/30-Decisions/ADR-9-internal",
        "db/shared": "projects/demo/30-Decisions/ADR-9-shared",
    }
