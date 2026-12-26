"""A shared KB page's text and chunks follow its project: they go when the
project is deleted, and change hands when the page's folder does."""

import asyncio
import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.kb.base import KbError, Page, SplitKb
from beacon.models import Project
from beacon.retrieval import memory_view, search
from tests.ai_helpers import execute
from tests.board_helpers import run_db
from tests.fakes.fake_kb import FakeKb
from tests.kb_share_helpers import (
    CONVENTIONS,
    NOW,
    PRIVATE,
    SHARED_PAGE,
    chunks,
    embed_all,
    knowledge,
    link,
    link_existing,
    pages,
    poll,
    scan,
)
from tests.ledger_helpers import make_project
from tests.test_kb_poller import delete_project_now

LATER = NOW + timedelta(days=1)
QUERY = "pytest fixtures"


@pytest.fixture
def fake() -> FakeKb:
    kb = FakeKb()
    kb.put_page(CONVENTIONS, SHARED_PAGE)
    kb.put_page(PRIVATE, "# Salary notes\n\nThe pytest fixtures budget is confidential.\n")
    return kb


def prepared(settings: Settings, fake: FakeKb) -> str:
    """Project ``demo`` with its shared page kept, chunked and embedded, and
    the enqueue cursor past it: the scan repeats the last timestamp it saw, so
    a page left there would be cut again even if nothing marked it changed."""
    demo = link(settings, "demo", "projects/demo")
    poll(settings, fake.kb())
    assert scan(settings) == 1
    embed_all(settings)
    execute(settings, "UPDATE embed_cursors SET last_seen_at = :at", at=NOW + timedelta(minutes=1))
    return demo


def delete(settings: Settings, slug: str) -> None:
    assert asyncio.run(delete_project_now(settings, slug)) is None


def move(settings: Settings, old: str, new: str) -> None:
    """Link ``projects/demo`` to ``new`` instead of ``old``, with no poll between."""

    async def unlink(db: AsyncSession) -> None:
        (await db.get_one(Project, old)).kb_path = None

    run_db(settings, unlink)
    link_existing(settings, new, "projects/demo")


class Unreadable(SplitKb):
    """A KB that lists its pages but fails to serve any of them."""

    async def read(self, path: str) -> Page | None:
        raise KbError(f"{path}: the KB answered 500")


def unreadable(fake: FakeKb) -> Unreadable:
    base = fake.kb()
    assert isinstance(base, SplitKb)
    return Unreadable(base.reader, base.writer)


def chat_finds(settings: Settings) -> list[str]:
    """The pages the operator's chat finds, over every project."""

    async def go(db: AsyncSession) -> list[str]:
        found = await search.search(db, None, settings, QUERY, kinds=["kb_page"])
        return [hit.source_id for hit in found.hits]

    return run_db(settings, go)


# --- a deleted project --------------------------------------------------------------


def test_deleting_the_project_forgets_the_text_and_its_chunks(
    ai_settings: Settings, fake: FakeKb
) -> None:
    prepared(ai_settings, fake)
    delete(ai_settings, "demo")
    poll(ai_settings, fake.kb(), LATER)
    row = pages(ai_settings)[CONVENTIONS]
    assert row.shared_body is None and row.share_updated_at == LATER
    assert row.content_sha256 is None and row.title is None and row.front_matter is None
    scan(ai_settings)
    assert chunks(ai_settings) == []


def test_the_chat_stops_quoting_a_deleted_projects_page_before_the_next_poll(
    ai_settings: Settings, fake: FakeKb
) -> None:
    prepared(ai_settings, fake)
    assert chat_finds(ai_settings) == [CONVENTIONS]
    delete(ai_settings, "demo")
    # The text and the chunk are still stored, both without a project.
    assert [row.project_id for row in chunks(ai_settings)] == [None]
    assert chat_finds(ai_settings) == []


def test_what_an_earlier_delete_left_behind_goes_with_the_next_poll(
    ai_settings: Settings, fake: FakeKb
) -> None:
    # What an older Beacon left: rows of no project, unchanged in the KB and
    # polled many times since, that still hold what was read.
    prepared(ai_settings, fake)
    delete(ai_settings, "demo")
    execute(ai_settings, "UPDATE kb_pages SET seen_at = :at", at=NOW + timedelta(minutes=30))
    poll(ai_settings, fake.kb(), LATER)
    scan(ai_settings)
    assert chunks(ai_settings) == []
    rows = pages(ai_settings)
    assert rows[CONVENTIONS].shared_body is None
    # Never shared, but its title and front matter were kept too.
    assert rows[PRIVATE].content_sha256 is None and rows[PRIVATE].title is None
    # Cleared once: the next poll finds nothing left to clear.
    poll(ai_settings, fake.kb(), LATER + timedelta(minutes=1))
    assert pages(ai_settings)[CONVENTIONS].share_updated_at == LATER


@pytest.mark.parametrize("polled_between", [False, True])
def test_a_new_project_with_the_same_slug_gets_the_page(
    ai_settings: Settings, fake: FakeKb, polled_between: bool
) -> None:
    # The chunk's text names the slug, so the new project's is the same text.
    old = prepared(ai_settings, fake)
    delete(ai_settings, "demo")
    if polled_between:
        poll(ai_settings, fake.kb(), NOW + timedelta(hours=1))
    new = link(ai_settings, "demo", "projects/demo")
    assert new != old
    poll(ai_settings, fake.kb(), LATER)
    scan(ai_settings)
    embed_all(ai_settings)
    assert [row.project_id for row in chunks(ai_settings)] == [new]
    found = knowledge(ai_settings, new, QUERY)
    assert found is not None and CONVENTIONS in found


# --- a folder linked to another project ---------------------------------------------


def test_a_page_that_moves_to_another_project_is_served_there_only(
    ai_settings: Settings, fake: FakeKb
) -> None:
    demo = prepared(ai_settings, fake)
    other = make_project(ai_settings, "other")
    move(ai_settings, demo, other)
    poll(ai_settings, fake.kb(), LATER)

    # Not cut again yet: the old project's chunk is stored, but not served,
    # and the panel says so.
    assert [row.project_id for row in chunks(ai_settings)] == [demo]
    assert knowledge(ai_settings, demo, QUERY) is None
    assert chat_finds(ai_settings) == []
    page = run_db(ai_settings, lambda db: memory_view.chunks(db, demo, skipped=True))
    assert [c.excluded for c in page.chunks] == [["not_shared"]]

    scan(ai_settings)
    embed_all(ai_settings)
    assert [row.project_id for row in chunks(ai_settings)] == [other]
    assert knowledge(ai_settings, demo, QUERY) is None
    found = knowledge(ai_settings, other, QUERY)
    assert found is not None and CONVENTIONS in found


@pytest.mark.parametrize("deleted", [False, True])
def test_a_page_that_cannot_be_read_still_leaves_its_old_project(
    ai_settings: Settings, fake: FakeKb, deleted: bool
) -> None:
    old = prepared(ai_settings, fake)
    if deleted:
        delete(ai_settings, "demo")
        new = link(ai_settings, "demo", "projects/demo")
    else:
        new = make_project(ai_settings, "other")
        move(ai_settings, old, new)
    poll(ai_settings, unreadable(fake), LATER)
    row = pages(ai_settings)[CONVENTIONS]
    assert (row.project_id, row.shared_body, row.title) == (new, None, None)
    assert knowledge(ai_settings, old, QUERY) is None
    scan(ai_settings)
    assert chunks(ai_settings) == []

    # Unchanged in the KB, but still owed a read: it is tried at every poll.
    fake.reads.clear()
    poll(ai_settings, unreadable(fake), LATER + timedelta(minutes=1))
    poll(ai_settings, fake.kb(), LATER + timedelta(minutes=2))
    assert CONVENTIONS in fake.reads
    scan(ai_settings)
    assert [row.project_id for row in chunks(ai_settings)] == [new]


def test_pages_that_moved_before_0048_are_cut_again(ai_settings: Settings, fake: FakeKb) -> None:
    spec = importlib.util.spec_from_file_location(
        "rechunk_moved",
        Path(__file__).parents[1] / "migrations/versions/0048_rechunk_moved_pages.py",
    )
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    # What an older Beacon left: the page is in its new project, its chunk in
    # the old one, and the cursor is past both. A second page never moved.
    stays = "projects/still/00-Canonical/style"
    fake.put_page(stays, SHARED_PAGE)
    still = link(ai_settings, "still", "projects/still")
    demo = link(ai_settings, "demo", "projects/demo")
    poll(ai_settings, fake.kb())
    scan(ai_settings)
    other = make_project(ai_settings, "other")
    move(ai_settings, demo, other)
    execute(
        ai_settings,
        "UPDATE kb_pages SET project_id = :new WHERE project_id = :old",
        new=other,
        old=demo,
    )
    execute(ai_settings, "UPDATE embed_cursors SET last_seen_at = :at", at=NOW + timedelta(hours=1))
    # The poller does not read an unchanged page again, so it stays wrong.
    poll(ai_settings, fake.kb(), LATER)
    scan(ai_settings)
    assert {row.source_id: row.project_id for row in chunks(ai_settings)} == {
        CONVENTIONS: demo,
        stays: still,
    }

    async def migrate(db: AsyncSession) -> None:
        await db.execute(text(migration.RECHUNK_SQL))

    run_db(ai_settings, migrate)
    assert pages(ai_settings)[stays].share_updated_at == NOW
    scan(ai_settings)
    assert {row.source_id: row.project_id for row in chunks(ai_settings)} == {
        CONVENTIONS: other,
        stays: still,
    }
