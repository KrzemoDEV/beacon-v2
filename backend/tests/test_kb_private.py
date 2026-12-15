"""``private`` ledger entries never reach the KB: not the digest, not the
daily log, not an ADR page (the KB export reads what every agent reads,
``shared`` entries only)."""

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.kb import render_digest, render_log
from beacon.ledger import queries, review
from beacon.models import KbWrite, Project
from tests.board_helpers import run_db
from tests.fakes.fake_kb import FakeKb
from tests.kb_helpers import seeded_kb
from tests.ledger_helpers import add, agent, make_project
from tests.test_kb_adr import requests, run
from tests.test_kb_render import DIGEST, TODAY_LOG, cycle, ledger_clock  # noqa: F401

MARK = "PRIVATE-MARK"


@pytest.fixture
def fake() -> FakeKb:
    return seeded_kb()


@pytest.fixture
def demo(settings: Settings) -> str:
    project_id = make_project(settings, "demo")

    async def go(db: AsyncSession) -> None:
        (await db.get_one(Project, project_id)).kb_path = "projects/demo"

    run_db(settings, go)
    return project_id


def accept(settings: Settings, project_id: str, entry_id: str) -> None:
    async def go(db: AsyncSession) -> None:
        project = await db.get_one(Project, project_id)
        await review.accept(db, OWNER, project, entry_id)

    run_db(settings, go)


def test_private_entries_reach_no_kb_page(settings: Settings, fake: FakeKb, demo: str) -> None:
    session = agent(settings, demo)
    private = {"visibility": "private"}
    # Every kind of entry a KB page shows, once private...
    add(settings, session, demo, summary=f"{MARK} finding", **private)
    add(settings, session, demo, type="question", summary=f"{MARK} question", **private)
    add(settings, session, demo, type="handoff", summary=f"{MARK} handoff", **private)
    add(settings, session, demo, type="convention", subject="p/waiting", summary=MARK, **private)
    secret_decision = add(
        settings, session, demo, type="decision", subject="p/accepted", summary=MARK, **private
    )
    accept(settings, demo, secret_decision.entry.id)
    # ...and a shared decision whose ADR page lists ledger entries.
    shared = add(
        settings,
        session,
        demo,
        type="decision",
        subject="db/pool",
        summary="Pool size 8",
        refs=[secret_decision.entry.id],
    )
    accept(settings, demo, shared.entry.id)

    cycle(settings, fake.kb())
    digest = fake.text(DIGEST) or ""
    log = fake.text(TODAY_LOG) or ""
    assert "Pool size 8" in digest and "Pool size 8" in log
    assert MARK not in digest
    assert MARK not in log

    # Only the shared decision got an ADR request, and its page names no
    # private entry.
    [request] = requests(settings)
    assert request.subject == "db/pool"
    done = run(settings, fake.kb(), request.id)
    assert done is not None and done.kb_ref is not None
    page = fake.text(done.kb_ref) or ""
    assert "Pool size 8" in page
    assert MARK not in page
    assert secret_decision.entry.id not in page

    # Nothing anywhere in the KB carries the private text.
    assert not [path for path in fake.pages if MARK in (fake.text(path) or "")]


def private_left_out(settings: Settings, path: str) -> int:
    async def go(db: AsyncSession) -> int:
        row = await db.scalar(select(KbWrite).where(KbWrite.path == path))
        assert row is not None
        return row.private_left_out

    return run_db(settings, go)


def test_the_pages_count_the_private_entries_they_leave_out(
    settings: Settings, fake: FakeKb, demo: str
) -> None:
    session = agent(settings, demo)
    add(settings, session, demo, summary="shared finding")
    cycle(settings, fake.kb())
    assert private_left_out(settings, DIGEST) == 0
    assert private_left_out(settings, TODAY_LOG) == 0

    private = {"visibility": "private"}
    add(settings, session, demo, summary=f"{MARK} finding", **private)
    add(settings, session, demo, type="question", summary=f"{MARK} question", **private)
    # The digest has no handoffs; the daily log lists them.
    add(settings, session, demo, type="handoff", summary=f"{MARK} handoff", **private)
    cycle(settings, fake.kb())
    assert private_left_out(settings, DIGEST) == 2
    assert private_left_out(settings, TODAY_LOG) == 3
    # A count only: the pages still carry nothing of the private entries.
    for path in (DIGEST, TODAY_LOG):
        page = fake.text(path) or ""
        assert "shared finding" in page
        assert MARK not in page


def test_the_private_count_is_exact_and_loads_no_private_entry(
    settings: Settings, fake: FakeKb, demo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count ignores the caps the pages read with, and comes from the
    database as a number: no private entry is ever turned into an Entry."""
    session = agent(settings, demo)
    add(settings, session, demo, summary="shared finding")
    for n in range(3):
        add(settings, session, demo, summary=f"{MARK} finding {n}", visibility="private")
    add(settings, session, demo, type="question", summary=f"{MARK} question", visibility="private")
    # A private answer still answers the panel's question: not left out.
    asked = add(settings, session, demo, type="question", summary=MARK, visibility="private")
    add(
        settings,
        session,
        demo,
        type="answer",
        summary=MARK,
        answers=asked.entry.id,
        visibility="private",
    )
    monkeypatch.setattr(render_digest, "FINDINGS_LOAD", 1)
    monkeypatch.setattr(render_log, "MAX_ENTRIES", 1)
    loaded = queries.Entry.from_row

    def no_private(row: Any) -> queries.Entry:
        assert row["visibility"] != "private", "a private entry was loaded"
        return loaded(row)

    monkeypatch.setattr(queries.Entry, "from_row", staticmethod(no_private))
    cycle(settings, fake.kb())
    assert private_left_out(settings, DIGEST) == 4  # three findings, one open question
    # The log lists every knowledge entry of the day: findings, questions, the answer.
    assert private_left_out(settings, TODAY_LOG) == 6
