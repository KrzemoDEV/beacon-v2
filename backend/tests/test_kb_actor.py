"""The KB link acts as its own kind of actor, ``kb``: the writer and the poller
are told apart from the chat (``orchestrator``) in the audit log and the
ledger, and get no right the chat has."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai import policy
from beacon.auth.principals import ORCHESTRATOR, Principal
from beacon.board import leases
from beacon.board import tasks as board_tasks
from beacon.config import Settings
from beacon.domain.actions import ActionName, Policy
from beacon.errors import DomainError, Forbidden
from beacon.kb import guard, poller, writes
from beacon.ledger import append, review
from beacon.models import Project
from tests.board_helpers import fetch, run_db
from tests.fakes.fake_kb import FakeKb
from tests.kb_helpers import seeded_kb
from tests.ledger_helpers import entry, make_project

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
ADR = "projects/demo/30-Decisions/ADR-001-use-postgres"
PAGE = "projects/demo/80-Agents/digest"


def actors(settings: Settings) -> list[tuple[str, str, str, str]]:
    rows = fetch(
        settings,
        "SELECT action, actor_kind, actor_id, outcome FROM audit "
        "WHERE action LIKE 'kb.%' ORDER BY id",
    )
    return [(r.action, r.actor_kind, r.actor_id, r.outcome) for r in rows]


def linked(settings: Settings) -> str:
    project_id = make_project(settings, "demo")

    async def go(db: AsyncSession) -> None:
        (await db.get_one(Project, project_id)).kb_path = "projects/demo"

    run_db(settings, go)
    return project_id


def poll(settings: Settings, fake: FakeKb) -> None:
    async def go(db: AsyncSession) -> None:
        await poller.poll(db, fake.kb(), now=NOW)

    run_db(settings, go)


def write_page(settings: Settings, fake: FakeKb, project_id: str, text: str) -> None:
    async def go(db: AsyncSession) -> None:
        await guard.write_owned_page(
            db, fake.kb(), project_id=project_id, path=PAGE, kind="digest", text=text, now=NOW
        )

    run_db(settings, go)


def test_the_writer_and_the_poller_are_kb_actors(settings: Settings) -> None:
    fake = seeded_kb()
    project_id = linked(settings)
    write_page(settings, fake, project_id, "v1")
    poll(settings, fake)  # the baseline
    fake.human_edit(PAGE, "the owner's notes")
    poll(settings, fake)

    assert actors(settings) == [
        ("kb.write", "kb", "kb-writer", "ok"),
        ("kb.write", "kb", "kb-poller", "refused"),
    ]


def test_a_decision_ended_in_the_kb_is_a_kb_entry_in_the_ledger(settings: Settings) -> None:
    fake = seeded_kb()
    linked(settings)
    poll(settings, fake)
    fake.human_edit(ADR, "---\nstatus: superseded\n---\n# ADR-001: Use Postgres\n")
    poll(settings, fake)

    rows = fetch(settings, "SELECT actor_kind, trust, source FROM ledger WHERE type = 'decision'")
    assert [(r.actor_kind, r.trust, r.source) for r in rows] == [("kb", "kb", "beacon://kb")]


# --- the same rights as before, and nothing of the chat's --------------------------

KB_ACTORS = [writes.WRITER, writes.POLLER]


def _refused(settings: Settings, work: Callable[[AsyncSession], Awaitable[object]]) -> DomainError:
    async def go(db: AsyncSession) -> DomainError:
        with pytest.raises(DomainError) as caught:
            await work(db)
        return caught.value

    return run_db(settings, go)


@pytest.mark.parametrize("actor", KB_ACTORS, ids=lambda p: p.id)
def test_a_kb_actor_cannot_change_the_board(settings: Settings, actor: Principal) -> None:
    async def create(db: AsyncSession) -> object:
        return await board_tasks.create_task(db, actor, board_tasks.TaskSpec(title="t", brief="b"))

    assert isinstance(_refused(settings, create), Forbidden)
    assert fetch(settings, "SELECT task_id FROM tasks") == []


def test_the_chat_still_can_change_the_board(settings: Settings) -> None:
    async def create(db: AsyncSession) -> str:
        task = await board_tasks.create_task(
            db, ORCHESTRATOR, board_tasks.TaskSpec(title="t", brief="b")
        )
        return task.task_id

    assert run_db(settings, create)


@pytest.mark.parametrize("actor", KB_ACTORS, ids=lambda p: p.id)
def test_a_kb_actor_cannot_use_a_human_or_session_path(
    settings: Settings, actor: Principal
) -> None:
    project_id = make_project(settings, "demo")

    async def set_policy(db: AsyncSession) -> object:
        return await policy.set_policy(db, actor, ActionName.ACK_SESSION, Policy.AUTO)

    async def accept(db: AsyncSession) -> object:
        project = await db.get_one(Project, project_id)
        return await review.accept(db, actor, project, "01J00000000000000000000000")

    async def write_ledger(db: AsyncSession) -> object:
        project = await db.get_one(Project, project_id)
        return await append.append_entry(db, actor, project, entry(), settings=settings)

    async def report(db: AsyncSession) -> object:
        return await leases.report_result(db, actor, "done", "r", settings=settings)

    for work in (set_policy, accept, write_ledger, report):
        assert isinstance(_refused(settings, work), Forbidden), work.__name__
    assert fetch(settings, "SELECT action FROM audit WHERE actor_kind = 'kb'") == []
