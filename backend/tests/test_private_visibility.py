"""A ``private`` ledger entry is for the panel alone (decision D6).

No reader other than the human in the panel ever gets it: not the SessionStart
digest, not the MCP ledger tools, not Beacon's chat tools, not the embedder,
not a checkpoint, not a KB page. The old third value, ``lan-only``, is refused
at the door instead of being mapped to anything.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.kb import writer
from beacon.ledger import jobs
from beacon.main import create_app
from beacon.models import Project
from beacon.retrieval import enqueue
from tests.ai_helpers import run_tool
from tests.board_helpers import fetch, run_db
from tests.conftest import make_event, reporter_auth
from tests.kb_helpers import seeded_kb
from tests.ledger_helpers import REMOTE, body, login, s_headers, world
from tests.test_mcp import call_tool

URL = "/api/ledger/entries"
SESSION = {"X-Beacon-Session": "s-1"}
SHARED = "Shared finding: who owns the cron job?"
MARK = "PRIVATE-MARK"
PRIVATE_ENTRIES: tuple[dict[str, Any], ...] = (
    {"summary": f"{MARK} finding"},
    {"type": "question", "summary": f"{MARK} question finding"},
    {"type": "decision", "subject": "db/secret", "summary": f"{MARK} decision finding"},
)


@pytest.fixture
def digest_on(settings: Settings) -> Settings:
    return settings.model_copy(update={"ledger_digest_enabled": True})


@pytest.fixture
def app(digest_on: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(digest_on)) as client:
        yield client


@pytest.fixture
def token(app: TestClient) -> str:
    """Project `demo`, session `s-1`: one shared question and three private
    entries (a finding, a question, a proposed decision). Returns the
    machine token."""
    token = world(app)
    entries = [{"type": "question", "summary": SHARED}]
    entries += [{**fields, "visibility": "private"} for fields in PRIVATE_ENTRIES]
    for fields in entries:
        response = app.post(URL, json=body(**fields), headers=s_headers(token))
        assert response.status_code == 201, response.text
    return token


def _project(settings: Settings) -> Project:
    async def go(db: AsyncSession) -> Project:
        return (await db.scalars(select(Project).where(Project.slug == "demo"))).one()

    return run_db(settings, go)


def test_the_session_start_digest_leaves_out_private_entries(app: TestClient, token: str) -> None:
    event = make_event(
        session_id="s-2", hook_event_name="SessionStart", status="idle", git_remote=REMOTE
    )

    response = app.post(
        "/events", json=event, headers={**reporter_auth(event), "X-Beacon-Hook-Output": "context"}
    )

    assert response.status_code == 200, response.text
    context = response.json()["hook_output"]["hookSpecificOutput"]["additionalContext"]
    assert SHARED in context and MARK not in context


def test_the_mcp_digest_and_search_leave_out_private_entries(app: TestClient, token: str) -> None:
    digest = call_tool(app, token, "ledger_digest", {}, headers=SESSION)
    found = call_tool(app, token, "ledger_search", {"query": "finding"}, headers=SESSION)

    assert SHARED in digest["structuredContent"]["digest"]
    assert MARK not in json.dumps(digest)
    assert [e["summary"] for e in found["structuredContent"]["result"]] == [SHARED]


def test_the_chat_tools_leave_out_private_entries(digest_on: Settings, token: str) -> None:
    digest = run_tool(digest_on, "ledger_digest", json.dumps({"project": "demo"}))
    found = run_tool(
        digest_on, "ledger_search", json.dumps({"query": "finding", "project": "demo"})
    )

    assert digest.ok and found.ok
    assert SHARED in digest.content and MARK not in digest.content
    assert SHARED in found.content and MARK not in found.content


def test_the_embedder_never_queues_a_private_entry(settings: Settings, token: str) -> None:
    run_db(settings, lambda db: enqueue.scan(db))

    queued = [row.content for row in fetch(settings, "SELECT content FROM embeddings")]

    assert any(SHARED in content for content in queued)
    assert not any(MARK in content for content in queued)


def test_a_checkpoint_leaves_out_private_entries(settings: Settings, token: str) -> None:
    project = _project(settings)

    async def checkpoint(db: AsyncSession) -> str:
        later = datetime.now(UTC) + timedelta(days=2)
        result = await jobs.checkpoint_project(db, project, later, every=1)
        assert result is not None
        text: str = result.entry.body[0]["text"]
        return text

    text = run_db(settings, checkpoint)

    assert SHARED in text and MARK not in text


def test_no_kb_page_shows_a_private_entry(settings: Settings, token: str) -> None:
    fake = seeded_kb()
    project_id = _project(settings).project_id

    async def export(db: AsyncSession) -> None:
        project = await db.get_one(Project, project_id)
        project.kb_path = "projects/demo"
        await db.flush()
        await writer.run(
            db, fake.kb(), now=datetime.now(UTC), zone=ZoneInfo("UTC"), settings=settings
        )

    run_db(settings, export)

    pages = {path: fake.text(path) or "" for path in fake.pages}
    assert any(SHARED in text for text in pages.values())
    assert [path for path, text in pages.items() if MARK in text] == []


def test_the_panel_reads_private_entries(app: TestClient, token: str) -> None:
    login(app)

    summaries = [e["summary"] for e in app.get("/api/projects/demo/ledger/entries").json()]

    assert sum(MARK in s for s in summaries) == len(PRIVATE_ENTRIES)


def test_the_retired_lan_only_visibility_is_refused_over_mcp(app: TestClient, token: str) -> None:
    result = call_tool(
        app,
        token,
        "ledger_append",
        {"type": "finding", "summary": "internal note", "visibility": "lan-only"},
        headers=SESSION,
    )

    assert result.get("isError") is True, result
    assert "'shared' or 'private'" in result["content"][0]["text"]


def test_the_retired_lan_only_visibility_is_refused_over_rest(app: TestClient, token: str) -> None:
    response = app.post(
        URL, json=body(summary="internal note", visibility="lan-only"), headers=s_headers(token)
    )

    assert response.status_code == 422
    assert "'shared' or 'private'" in response.text
