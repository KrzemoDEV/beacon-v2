"""Creating an ADR page when a decision is accepted."""

import hashlib
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.kb import adr, adr_render, frontmatter
from beacon.kb.adr_content import AdrConsequences, AdrDraftContent, AdrOption
from beacon.kb.base import KnowledgeBase, SplitKb
from beacon.kb.silverbullet import SilverBulletKb
from beacon.ledger import queries, review
from beacon.models import AuditEntry, Job, KbAdrRequest, LedgerCurrent, Project
from tests.board_helpers import run_db
from tests.fakes.fake_kb import FakeKb
from tests.kb_helpers import ADR_TEMPLATE, seeded_kb, use_kb
from tests.ledger_helpers import add, agent, make_project
from tests.test_kb_poller import delete_project_now

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 28)

# The shape of a project whose ADRs are ADR-021_Title and whose template
# is a page among them, with the status in the body (no front matter map).
CLEANSTACK_TEMPLATE = """---
decision_id: ADR-XXX
status: proposed
---
# ADR-XXX: {{title}}

**Status:** Proposed

## Context
Why?

## Decision
What?

## Consequences
So what?
"""


# --- naming --------------------------------------------------------------------------


def test_next_number_skips_gaps_and_mixed_separators() -> None:
    pages = {
        "p/30-Decisions/ADR-001-a",
        "p/30-Decisions/ADR-005-b",
        "p/30-Decisions/ADR_010_Title_Case",
        "p/30-Decisions/_TEMPLATE_Decision",
        "p/30-Decisions/old/ADR-099-nested",
        "q/30-Decisions/ADR-500-other-project",
    }
    assert adr_render.next_number(pages, "p") == 11
    assert adr_render.next_number(set(), "p") == 1
    assert adr_render.style_of(pages, "p") == adr_render.Style("_", "_", True)
    assert adr_render.style_of({"p/30-Decisions/ADR-042-beacon-kb-link"}, "p") == adr_render.Style()


def test_slug_and_path() -> None:
    assert (
        adr_render.slug("Use Postgres 17, not MySQL!", adr_render.Style())
        == "use-postgres-17-not-mysql"
    )
    assert adr_render.slug("Zażółć gęślą jaźń", adr_render.Style()) == "zazoc-gesla-jazn"
    assert adr_render.slug("Pool size 8", adr_render.Style("_", "_", True)) == "Pool_Size_8"
    assert adr_render.slug("!!!", adr_render.Style()) == "decision"
    assert (
        adr_render.page_path("projects/x", 7, "Pool size 8", adr_render.Style())
        == "projects/x/30-Decisions/ADR-007-pool-size-8"
    )


# --- rendering ------------------------------------------------------------------------


def content(
    summary: str = "Pool size 8", context: str = "We measured it."
) -> adr_render.AdrContent:
    return adr_render.AdrContent(
        title=summary,
        context=context,
        decision=f"{summary}\n\nAccepted in Beacon by the panel user on 2026-11-28.",
        ledger_lines=("- 3 · decision/proposed · Pool size 8 · 01JAAAAAAAAAAAAAAAAAAAAAAA",),
        entry_id="01JBBBBBBBBBBBBBBBBBBBBBBB",
    )


def test_render_from_a_template_with_a_frontmatter_map() -> None:
    text = adr_render.render(ADR_TEMPLATE, number=7, today=TODAY, content=content())
    meta, body = frontmatter.split(text)
    assert meta == {
        "decision_id": "ADR-007",
        "date": "2026-11-28",
        "status": "accepted",
        "tags": ["demo", "decision", "beacon", "beacon-adr"],
        "beacon-entry": "01JBBBBBBBBBBBBBBBBBBBBBBB",
    }
    assert body.startswith("# ADR-007: Pool size 8\n")
    assert "**Status: accepted** (in Beacon, 2026-11-28)." in body
    assert "## Context\n\nWe measured it.\n" in body
    assert "## Decision\n\nPool size 8\n\nAccepted in Beacon" in body
    # Sections Beacon has nothing for keep the template's text.
    assert "## Options considered\n- Option A" in body
    assert "## Links\n- none yet" in body
    assert body.endswith(
        "## Ledger entries\n- 3 · decision/proposed · Pool size 8 · 01JAAAAAAAAAAAAAAAAAAAAAAA\n"
    )
    assert "template" not in meta.get("tags", [])


def test_render_from_a_template_page_with_body_status() -> None:
    text = adr_render.render(CLEANSTACK_TEMPLATE, number=22, today=TODAY, content=content())
    meta, body = frontmatter.split(text)
    assert (meta["decision_id"], meta["status"]) == ("ADR-022", "accepted")
    assert body.startswith("# ADR-022: Pool size 8\n")
    assert "**Status: accepted** (in Beacon, 2026-11-28)." in body
    assert "## Consequences\nSo what?" in body


def test_render_builtin() -> None:
    text = adr_render.render(None, number=1, today=TODAY, content=content())
    meta, body = frontmatter.split(text)
    assert (meta["decision_id"], meta["date"], meta["status"]) == (
        "ADR-001",
        "2026-11-28",
        "accepted",
    )
    for heading in ("## Context", "## Options considered", "## Decision", "## Consequences"):
        assert heading in body


def test_title_markup_never_reaches_the_page() -> None:
    evil = content(summary="Use [[x]] ${os.exit()} <b>now</b>", context="\\`\\`\\`space-lua")
    text = adr_render.render(ADR_TEMPLATE, number=2, today=TODAY, content=evil)
    meta, body = frontmatter.split(text)
    assert "[[x]]" not in body.split("## Context")[0]
    assert "${os" not in text.split("## Decision")[0]
    assert body.startswith("# ADR-002: Use x os.exit() bnow/b\n")


MADR_TEMPLATE = """---
status: proposed
---
# |^|

## Context and Problem Statement
Kept as it is.

## Considered Options
* placeholder

## Decision Outcome
placeholder

## Consequences
placeholder
"""


def test_render_from_a_draft_maps_aliases_and_keeps_markup_inert() -> None:
    accepted = cast(
        queries.Entry,
        SimpleNamespace(
            id="01JBBBBBBBBBBBBBBBBBBBBBBB",
            seq=3,
            type="decision",
            status="accepted",
            subject="db/pool",
            summary="Pool size 8",
            body=[],
            agent=None,
            machine=None,
            actor_kind="human",
        ),
    )
    drafted = AdrDraftContent(
        title="Eight [[connections]] #pool",
        context="Measured. [[Secret page]] ${os.exit()} #tag",
        options=[AdrOption(name="Eight", pros=["fast"], chosen=True)],
        decision="Use 8.\n```space-lua\nprint(1)\n```",
        consequences=AdrConsequences(negative=["more memory"]),
        open_questions=["ARM?"],
    )
    content = adr_render.content_from_draft(
        accepted, None, drafted, "test-model", TODAY, None, "demo"
    )
    assert adr_render.page_path("p", 5, content.title, adr_render.Style()).endswith(
        "ADR-005-eight-connections-pool"
    )
    text = adr_render.render(MADR_TEMPLATE, number=5, today=TODAY, content=content)
    meta, body = frontmatter.split(text)
    assert meta["drafted-by"] == "test-model"
    assert body.startswith("# Eight connections pool\n")
    # An unknown heading keeps the template's text; aliases are filled.
    assert "## Context and Problem Statement\nKept as it is." in body
    assert "## Considered Options\n\n### Eight (chosen)\n- Pro: fast" in body
    assert "## Decision Outcome\n\nUse 8." in body
    assert "- Negative: more memory" in body
    assert "## Open questions\n\n- ARM?" in body
    for markup in ("[[Secret page]]", "${", " #tag", "```space-lua", "placeholder"):
        assert markup not in body


TWO_CONTEXTS = """---
status: proposed
---
# ADR-XXX: |^|

## Context
first

## Context
second

## Decision outcome
Kept on a template render.
"""


def test_a_template_render_fills_every_context_and_no_alias() -> None:
    text = adr_render.render(TWO_CONTEXTS, number=3, today=TODAY, content=content())
    _, body = frontmatter.split(text)
    assert body.count("## Context\n\nWe measured it.\n") == 2
    assert "## Decision outcome\nKept on a template render." in body


def test_draft_sections_the_template_lacks_are_appended() -> None:
    template = "---\nstatus: proposed\n---\n# |^|\n\n## Context and Problem Statement\nKept.\n"
    drafted = adr_render.AdrContent(
        title="T",
        context="ctx",
        decision="dec",
        ledger_lines=(),
        entry_id="e",
        options="opts",
        consequences="cons",
        drafted_by="m",
    )
    _, body = frontmatter.split(adr_render.render(template, number=1, today=TODAY, content=drafted))
    for section in (
        "## Context\n\nctx",
        "## Options considered\n\nopts",
        "## Decision\n\ndec",
        "## Consequences\n\ncons",
    ):
        assert section in body
    assert "## Context and Problem Statement\nKept." in body


# --- the job against the fake KB ------------------------------------------------------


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


def propose_and_accept(
    settings: Settings, project_id: str, visibility: str = "shared", subject: str = "db/pool"
) -> int:
    """Returns the accepted entry's seq."""
    proposal = add(
        settings,
        agent(settings, project_id, f"s-{subject}"),
        project_id,
        type="decision",
        subject=subject,
        summary="Pool size 8",
        body=[{"kind": "text", "text": "Benchmarks: 8 is the knee. [[not a link]]"}],
        visibility=visibility,
    )

    async def go(db: AsyncSession) -> int:
        project = await db.get_one(Project, project_id)
        return (await review.accept(db, OWNER, project, proposal.entry.id)).entry.seq

    return run_db(settings, go)


def requests(settings: Settings) -> list[KbAdrRequest]:
    async def go(db: AsyncSession) -> list[KbAdrRequest]:
        return list(await db.scalars(select(KbAdrRequest).order_by(KbAdrRequest.id)))

    return run_db(settings, go)


def run(settings: Settings, kb: KnowledgeBase | None, request_id: int) -> KbAdrRequest | None:
    async def go(db: AsyncSession) -> KbAdrRequest | None:
        return await adr.run_request(db, kb, request_id, now=NOW, panel_url=None)

    return run_db(settings, go)


def test_accepting_queues_one_request_and_a_job(settings: Settings, demo: str) -> None:
    seq = propose_and_accept(settings, demo)
    [request] = requests(settings)
    assert (request.ledger_seq, request.subject, request.state) == (seq, "db/pool", "pending")

    async def queued(db: AsyncSession) -> list[tuple[str, dict[str, int]]]:
        return [(j.kind, j.payload) for j in await db.scalars(select(Job))]

    assert run_db(settings, queued) == [("kb.create_adr", {"request_id": request.id})]


def test_private_or_unlinked_decisions_get_no_adr(settings: Settings, demo: str) -> None:
    propose_and_accept(settings, demo, visibility="private")
    other = make_project(settings, "other")
    propose_and_accept(settings, other, subject="x/y")
    assert requests(settings) == []


def test_create_the_adr(settings: Settings, fake: FakeKb, demo: str) -> None:
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    done = run(settings, fake.kb(), request.id)
    path = "projects/demo/30-Decisions/ADR-004-pool-size-8"
    assert done is not None
    assert (done.state, done.kb_ref, done.adr_number, done.attempts) == ("created", path, 4, 1)
    page = fake.text(path) or ""
    meta, body = frontmatter.split(page)
    assert (meta["decision_id"], meta["status"]) == ("ADR-004", "accepted")
    assert "Benchmarks: 8 is the knee. \\[\\[not a link\\]\\]" in body
    assert "## Ledger entries" in body

    async def kb_ref(db: AsyncSession) -> str | None:
        return (await db.get_one(LedgerCurrent, (demo, "db/pool"))).kb_ref

    assert run_db(settings, kb_ref) == path

    async def audited(db: AsyncSession) -> list[tuple[str, str | None, str | None]]:
        rows = await db.execute(
            select(AuditEntry.action, AuditEntry.target, AuditEntry.payload_digest).where(
                AuditEntry.action == "kb.create"
            )
        )
        return [(action, target, sha) for action, target, sha in rows]

    assert run_db(settings, audited) == [
        ("kb.create", path, hashlib.sha256(page.encode()).hexdigest())
    ]
    # Retrying the job (a duplicate delivery) never creates a second page.
    run(settings, fake.kb(), request.id)
    adrs = [p for p in fake.pages if p.startswith("projects/demo/30-Decisions/ADR-")]
    assert len(adrs) == 4


def test_a_page_that_appears_meanwhile_takes_the_next_number(
    settings: Settings, fake: FakeKb, demo: str
) -> None:
    class Racing(SplitKb):
        """Someone creates exactly our page between our listing and our PUT."""

        raced = False

        async def create(self, path: str, text: str) -> int:
            if not self.raced:
                self.raced = True
                fake.put_page(path, "a human was faster")
            return await super().create(path, text)

    base = fake.kb()
    assert isinstance(base, SplitKb)
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    done = run(settings, Racing(base.reader, base.writer), request.id)
    assert done is not None and done.adr_number == 5
    assert fake.text("projects/demo/30-Decisions/ADR-004-pool-size-8") == "a human was faster"


def test_a_crashed_attempt_is_adopted_not_duplicated(
    settings: Settings, fake: FakeKb, demo: str
) -> None:
    propose_and_accept(settings, demo)
    [request] = requests(settings)

    async def crash(db: AsyncSession) -> None:
        await adr.run_request(db, fake.kb(), request.id, now=NOW, panel_url=None)
        await db.rollback()  # the worker died before committing

    run_db(settings, crash)
    done = run(settings, fake.kb(), request.id)
    assert done is not None and done.kb_ref == "projects/demo/30-Decisions/ADR-004-pool-size-8"
    assert [p for p in fake.pages if "ADR-005" in p] == []


def test_the_project_can_be_deleted_while_its_adr_is_being_written(
    settings: Settings, fake: FakeKb, demo: str
) -> None:
    """Nothing is held while the KB answers, so the delete goes through (not
    a 409 ``project_busy``), and the attempt then finds its request gone."""
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    outcomes: list[str | None] = []

    class DeletingWhileWritten(SplitKb):
        async def create(self, path: str, text: str) -> int:
            outcomes.append(await delete_project_now(settings, "demo"))
            return await super().create(path, text)

    base = fake.kb()
    assert isinstance(base, SplitKb)
    done = run(settings, DeletingWhileWritten(base.reader, base.writer), request.id)

    assert outcomes == [None]
    assert done is None
    assert requests(settings) == []


def test_failures_retry_then_fail_then_retry_from_the_panel(
    settings: Settings, fake: FakeKb, demo: str, user_client: TestClient
) -> None:
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    # Writes off: fails at once, with a reason the panel shows.
    done = run(settings, fake.kb(writable=False), request.id)
    assert done is not None and done.state == "failed"
    assert "BEACON_KB_WRITE_URL" in (done.error or "")

    use_kb(user_client, fake.kb())
    response = user_client.post(f"/api/kb/adr-requests/{request.id}/retry")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "pending"
    assert user_client.post(f"/api/kb/adr-requests/{request.id}/retry").status_code == 409
    assert run(settings, fake.kb(), request.id) is not None
    assert requests(settings)[0].state == "created"


def test_an_unreachable_kb_is_retried_with_backoff(settings: Settings, demo: str) -> None:
    async def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    broken = SilverBulletKb("http://kb.test/.fs", transport=httpx2.MockTransport(down))
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    for attempt in range(1, adr.MAX_ATTEMPTS + 1):
        done = run(settings, SplitKb(broken, broken), request.id)
        assert done is not None and done.attempts == attempt
    assert requests(settings)[0].state == "failed"

    async def keys(db: AsyncSession) -> list[str | None]:
        return sorted(j.dedupe_key for j in await db.scalars(select(Job)) if j.dedupe_key)

    assert len(run_db(settings, keys)) == adr.MAX_ATTEMPTS  # first + 4 retries


def test_preview_endpoint(
    settings: Settings, fake: FakeKb, demo: str, user_client: TestClient
) -> None:
    proposal = add(
        settings, agent(settings, demo), demo, type="decision", subject="a/b", summary="Do it"
    )
    url = f"/api/projects/demo/decisions/{proposal.entry.seq}/adr-preview"
    assert user_client.get(url).status_code == 409  # the KB link is off
    use_kb(user_client, fake.kb(writable=False))
    preview = user_client.get(url)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["path"] == "projects/demo/30-Decisions/ADR-004-do-it"
    assert body["template_path"] == "projects/demo/_templates/decision"
    assert "# ADR-004: Do it" in body["markdown"]
    assert fake.puts == []
    assert user_client.get("/api/projects/demo/decisions/999/adr-preview").status_code == 404


def test_a_new_decision_on_a_subject_names_the_adr_it_supersedes(
    settings: Settings, fake: FakeKb, demo: str, user_client: TestClient
) -> None:
    first_seq = propose_and_accept(settings, demo)
    [first] = requests(settings)
    assert first.supersedes_ref is None  # nothing was in force on db/pool
    done = run(settings, fake.kb(), first.id)
    assert done is not None and done.kb_ref is not None
    old = done.kb_ref
    assert "Supersedes" not in (fake.text(old) or "")

    proposal = add(
        settings,
        agent(settings, demo, "s-again"),
        demo,
        type="decision",
        subject="db/pool",
        summary="Pool size 16",
    )
    use_kb(user_client, fake.kb(writable=False))

    def preview(seq: int) -> dict[str, Any]:
        response = user_client.get(f"/api/projects/demo/decisions/{seq}/adr-preview")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    shown = preview(proposal.entry.seq)
    assert shown["supersedes_kb_ref"] == old
    assert f"Supersedes: [[{old}]]" in shown["markdown"]

    async def accept(db: AsyncSession) -> int:
        project = await db.get_one(Project, demo)
        return (await review.accept(db, OWNER, project, proposal.entry.id)).entry.seq

    second_seq = run_db(settings, accept)
    second = requests(settings)[1]
    # Captured at acceptance: the job runs after the accepted slot moved on.
    assert second.supersedes_entry_id == first.entry_id
    created = run(settings, fake.kb(), second.id)
    assert created is not None and created.kb_ref is not None
    assert created.supersedes_ref == old
    assert f"Supersedes: [[{old}]]" in (fake.text(created.kb_ref) or "")
    # The old ADR page is never edited.
    assert "Supersedes" not in (fake.text(old) or "")
    # Once decided, there is nothing left to preview a replacement for.
    for seq in (proposal.entry.seq, second_seq, first_seq):
        assert preview(seq)["supersedes_kb_ref"] is None


def _decide(settings: Settings, project_id: str, entry_id: str, *, retract: bool = False) -> int:
    async def go(db: AsyncSession) -> int:
        project = await db.get_one(Project, project_id)
        if retract:
            return (await review.retract(db, OWNER, project, entry_id, "wrong")).entry.seq
        return (await review.accept(db, OWNER, project, entry_id)).entry.seq

    return run_db(settings, go)


def _propose(settings: Settings, project_id: str, session: str, summary: str) -> queries.Entry:
    appended = add(
        settings,
        agent(settings, project_id, session),
        project_id,
        type="decision",
        subject="db/pool",
        summary=summary,
    )
    return appended.entry


def test_a_retracted_decision_is_not_superseded(
    settings: Settings, fake: FakeKb, demo: str, user_client: TestClient
) -> None:
    propose_and_accept(settings, demo)
    [first] = requests(settings)
    done = run(settings, fake.kb(), first.id)
    assert done is not None and done.kb_ref is not None
    _decide(settings, demo, first.entry_id, retract=True)

    proposal = _propose(settings, demo, "s-later", "Pool size 16")
    use_kb(user_client, fake.kb(writable=False))
    url = f"/api/projects/demo/decisions/{proposal.seq}/adr-preview"
    shown = user_client.get(url).json()
    assert shown["supersedes_kb_ref"] is None

    _decide(settings, demo, proposal.id)
    second = requests(settings)[1]
    assert second.supersedes_entry_id is None
    created = run(settings, fake.kb(), second.id)
    assert created is not None and created.kb_ref is not None
    assert created.supersedes_ref is None
    assert "Supersedes" not in (fake.text(created.kb_ref) or "")


def test_two_acceptances_close_together_name_the_right_page(
    settings: Settings, fake: FakeKb, demo: str
) -> None:
    """The second decision is accepted before the first one's page exists:
    the page it replaces is looked up when the second page is written."""
    propose_and_accept(settings, demo)
    _decide(settings, demo, _propose(settings, demo, "s-quick", "Pool size 16").id)
    first, second = requests(settings)
    assert second.supersedes_entry_id == first.entry_id

    done = run(settings, fake.kb(), first.id)
    assert done is not None and done.kb_ref is not None
    created = run(settings, fake.kb(), second.id)
    assert created is not None and created.kb_ref is not None
    assert created.supersedes_ref == done.kb_ref
    assert f"Supersedes: [[{done.kb_ref}]]" in (fake.text(created.kb_ref) or "")
