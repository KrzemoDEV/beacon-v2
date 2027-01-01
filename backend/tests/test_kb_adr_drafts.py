"""ADR drafts written by a model and reviewed by the operator (decision #47)."""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import config
from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden
from beacon.kb import adr, adr_drafts, adr_generate, frontmatter
from beacon.kb.adr_content import AdrDraftContent, AdrDraftError, AdrOption, AdrSource
from beacon.kb.adr_generate import DraftInputs, Generated
from beacon.models import Job, KbAdrDraft, KbAdrRequest, Project
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, run_db, session_principal
from tests.fakes.fake_kb import FakeKb
from tests.review_helpers import TASK, add_task
from tests.test_kb_adr import NOW, demo, fake, propose_and_accept, requests, run  # noqa: F401

MODEL = "test-strong"

EVIL = AdrDraftContent(
    title="Pool size eight [[Secret]]",
    context="Benchmarks say 8. [[Other page]] ${os.exit()} #urgent",
    options=[
        AdrOption(name="Eight", pros=["fast"], chosen=True),
        AdrOption(name="Sixteen ```space-lua", cons=["memory"]),
    ],
    decision="Use 8.\n```space-lua\nprint(1)\n```",
    open_questions=["Re-measure on ARM?"],
    cited_seqs=[1],
    paths=["backend/db.py"],
)


@pytest.fixture
def ai_on(ai_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Acceptances see AI on (``adr.request_adr`` reads the process settings)."""
    monkeypatch.setattr(config, "get_settings", lambda: ai_settings)
    return ai_settings


@pytest.fixture
def panel(ai_on: Settings) -> Iterator[TestClient]:
    from beacon.main import create_app
    from tests.conftest import PASSWORD

    with TestClient(create_app(ai_on)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


@pytest.fixture
def generated(monkeypatch: pytest.MonkeyPatch) -> list[DraftInputs]:
    """``adr_generate.generate`` answers EVIL; records its calls."""
    calls: list[DraftInputs] = []

    async def answer(db: AsyncSession, inputs: DraftInputs, settings: Settings) -> Generated:
        calls.append(inputs)
        return Generated(
            content=EVIL,
            sources=[AdrSource(kind="ledger", ref="#1", title="Pool size 8")],
            head_sha="abc",
            task_id=None,
            repo="o/r",
            pull_number=12,
        )

    monkeypatch.setattr(adr_generate, "generate", answer)
    return calls


def jobs_of(settings: Settings, kind: str) -> list[Any]:
    return fetch(settings, "SELECT payload FROM jobs WHERE kind = :kind ORDER BY id", kind=kind)


def run_draft_job(settings: Settings, draft_id: int) -> None:
    payload = {"draft_id": draft_id}
    run_db(settings, lambda db: handlers[adr_drafts.JOB](job_context(db, payload, settings)))


def draft_row(settings: Settings, draft_id: int) -> KbAdrDraft:
    async def go(db: AsyncSession) -> KbAdrDraft:
        return await db.get_one(KbAdrDraft, draft_id)

    return run_db(settings, go)


def generate(client: TestClient, request_id: int, **fields: Any) -> Any:
    return client.post(f"/api/kb/adr-requests/{request_id}/draft", json={"model": MODEL, **fields})


def health(client: TestClient) -> int:
    count: int = client.get("/api/ledger/health").json()["adrs_awaiting"]
    return count


# --- acceptance -------------------------------------------------------------------------


def test_ai_on_waits_for_a_draft(ai_on: Settings, demo: str, panel: TestClient) -> None:  # noqa: F811
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    assert (request.state, request.generator) == ("awaiting_draft", None)
    assert jobs_of(ai_on, adr.JOB) == []
    assert health(panel) == 1

    async def archive(db: AsyncSession) -> None:
        (await db.get_one(Project, demo)).archived_at = NOW

    run_db(ai_on, archive)
    assert health(panel) == 0


def test_ai_off_is_unchanged(settings: Settings, demo: str) -> None:  # noqa: F811
    propose_and_accept(settings, demo)
    [request] = requests(settings)
    assert (request.state, request.generator) == ("pending", "template")
    assert len(jobs_of(settings, adr.JOB)) == 1


def test_private_decisions_get_no_request(ai_on: Settings, demo: str, panel: TestClient) -> None:  # noqa: F811
    propose_and_accept(ai_on, demo, visibility="private")
    assert requests(ai_on) == []
    publish = panel.post("/api/kb/adr-requests/1/publish", json={"from_template": True})
    assert publish.status_code == 404


# --- generating -------------------------------------------------------------------------


def test_generate_runs_the_job_and_stores_the_draft(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    started = generate(panel, request.id, pull=12)
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["request"]["state"] == "generating"
    assert body["latest"]["status"] == "generating"
    assert health(panel) == 0
    # A second request while one is open.
    assert generate(panel, request.id).status_code == 409
    [job] = jobs_of(ai_on, adr_drafts.JOB)
    draft_id = job.payload["draft_id"]
    run_draft_job(ai_on, draft_id)
    assert generated[0].pull == 12
    view = panel.get(f"/api/kb/adr-requests/{request.id}/draft").json()
    assert view["request"]["state"] == "drafted"
    assert view["current"]["content"]["title"] == EVIL.title
    assert view["current"]["sources"][0]["ref"] == "#1"
    assert (view["latest"], view["stale"]) == (None, False)
    assert health(panel) == 1
    # Audit rows carry no draft text.
    audit = fetch(ai_on, "SELECT detail FROM audit WHERE action = :a", a=adr_drafts.GENERATE_ACTION)
    assert all("Benchmarks" not in (row.detail or "") for row in audit)


def test_a_failed_generation_goes_back_and_keeps_the_error(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(db: AsyncSession, inputs: DraftInputs, settings: Settings) -> Generated:
        raise AdrDraftError("GitHub is off")

    monkeypatch.setattr(adr_generate, "generate", boom)
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    draft_id = generate(panel, request.id).json()["latest"]["id"]
    run_draft_job(ai_on, draft_id)
    view = panel.get(f"/api/kb/adr-requests/{request.id}/draft").json()
    assert view["request"]["state"] == "awaiting_draft"
    assert view["current"] is None
    assert (view["latest"]["status"], view["latest"]["error"]) == ("failed", "GitHub is off")


def test_begin_skips_a_generation_failed_meanwhile_and_the_sweep_fails_lost_ones(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    draft_id = generate(panel, request.id).json()["latest"]["id"]

    async def backdate(db: AsyncSession) -> None:
        await db.execute(update(KbAdrDraft).values(created_at=NOW - timedelta(days=1)))

    run_db(ai_on, backdate)
    # Its job still waits for its turn: slow, not lost.
    assert run_db(ai_on, adr_drafts.fail_stale) == 0
    assert draft_row(ai_on, draft_id).status == "generating"

    fetch(ai_on, "DELETE FROM jobs WHERE kind = :kind RETURNING 1", kind=adr_drafts.JOB)
    assert run_db(ai_on, adr_drafts.fail_stale) == 1
    row = draft_row(ai_on, draft_id)
    assert (row.status, row.error) == ("failed", adr_drafts.STALE_ERROR)
    assert requests(ai_on)[0].state == "awaiting_draft"
    run_draft_job(ai_on, draft_id)
    assert generated == []
    assert draft_row(ai_on, draft_id).status == "failed"


def test_a_job_given_up_by_the_worker_is_stale(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    generate(panel, request.id)

    async def give_up(db: AsyncSession) -> None:
        await db.execute(update(Job).where(Job.kind == adr_drafts.JOB).values(failed_at=NOW))

    run_db(ai_on, give_up)
    # The next request sweeps it first, so it is not refused as open.
    assert generate(panel, request.id).status_code == 202


def test_rate_limit_and_ai_off_and_unknown_model(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    assert generate(panel, request.id, model="nope").status_code == 422
    both = generate(panel, request.id, pull=1, compare="main...dev")
    assert both.status_code == 422
    limited = ai_on.model_copy(update={"adr_generate_per_hour": 1})

    async def twice(db: AsyncSession) -> None:
        await adr_drafts.request_generation(
            db,
            OWNER,
            request.id,
            model=MODEL,
            pull=None,
            compare=None,
            replace_edits=False,
            settings=limited,
        )
        await db.commit()
        await db.execute(update(KbAdrRequest).values(state="awaiting_draft"))
        await db.execute(update(KbAdrDraft).values(status="failed"))
        await adr_drafts.request_generation(
            db,
            OWNER,
            request.id,
            model=MODEL,
            pull=None,
            compare=None,
            replace_edits=False,
            settings=limited,
        )

    with pytest.raises(Exception, match="BEACON_ADR_GENERATE_PER_HOUR"):
        run_db(ai_on, twice)
    off = ai_on.model_copy(update={"ai_base_url": None})

    async def when_off(db: AsyncSession) -> None:
        await adr_drafts.request_generation(
            db,
            OWNER,
            request.id,
            model=MODEL,
            pull=None,
            compare=None,
            replace_edits=False,
            settings=off,
        )

    with pytest.raises(Conflict, match="AI is off"):
        run_db(ai_on, when_off)


def test_only_the_operator_drafts(ai_on: Settings, demo: str) -> None:  # noqa: F811
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    session = session_principal()

    async def as_session(db: AsyncSession) -> None:
        await adr_drafts.request_generation(
            db,
            session,
            request.id,
            model=MODEL,
            pull=None,
            compare=None,
            replace_edits=False,
            settings=ai_on,
        )

    async def publish_as_session(db: AsyncSession) -> None:
        await adr_drafts.publish(db, session, request.id, from_template=True, now=NOW)

    for attempt in (as_session, publish_as_session):
        with pytest.raises(Forbidden):
            run_db(ai_on, attempt)


# --- editing and publishing ---------------------------------------------------------------


def drafted(ai_on: Settings, demo: str, panel: TestClient) -> int:  # noqa: F811
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    draft_id = generate(panel, request.id).json()["latest"]["id"]
    run_draft_job(ai_on, draft_id)
    return request.id


def test_edit_validation_and_replace_edits(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    request_id = drafted(ai_on, demo, panel)
    url = f"/api/kb/adr-requests/{request_id}/draft"
    content = EVIL.model_dump(mode="json")
    assert panel.put(url, json={**content, "title": "x" * 500}).status_code == 422
    assert panel.put(url, json={**content, "extra": 1}).status_code == 422
    edited = panel.put(url, json={**content, "title": "Pool of eight"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["current"]["edited"] is True
    refused = generate(panel, request_id)
    assert (refused.status_code, refused.json()["code"]) == (409, "adr_edited")
    assert generate(panel, request_id, replace_edits=True).status_code == 202
    # No edits while generating.
    assert panel.put(url, json=content).status_code == 409
    publish = panel.post(f"/api/kb/adr-requests/{request_id}/publish", json={})
    assert publish.status_code == 409


def test_publish_from_draft_never_calls_the_model_again(
    ai_on: Settings,
    demo: str,  # noqa: F811
    fake: FakeKb,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    request_id = drafted(ai_on, demo, panel)
    assert len(generated) == 1
    published = panel.post(f"/api/kb/adr-requests/{request_id}/publish", json={})
    assert published.status_code == 200, published.text
    assert (published.json()["state"], published.json()["generator"]) == ("pending", "model")
    kb = fake.kb()

    async def failing_create(path: str, text: str) -> None:
        from beacon.kb.base import KbError

        raise KbError("down")

    real_create = kb.create
    kb.create = failing_create  # type: ignore[method-assign]
    assert run(ai_on, kb, request_id).state == "pending"  # type: ignore[union-attr]
    kb.create = real_create  # type: ignore[method-assign]
    done = run(ai_on, kb, request_id)
    assert done is not None and done.state == "created"
    assert len(generated) == 1
    assert done.kb_ref == "projects/demo/30-Decisions/ADR-004-pool-size-eight-secret"
    page = fake.text(done.kb_ref or "") or ""
    meta, body = frontmatter.split(page)
    assert meta["drafted-by"] == MODEL
    assert "# ADR-004: Pool size eight Secret" in body
    assert "[[Other page]]" not in body and "${" not in body and " #urgent" not in body
    assert "```space-lua" not in body


def test_publish_from_template_with_ai_off(
    settings: Settings,
    ai_on: Settings,
    demo: str,  # noqa: F811
    fake: FakeKb,  # noqa: F811
    client: TestClient,
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    from tests.conftest import PASSWORD

    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
    published = client.post(
        f"/api/kb/adr-requests/{request.id}/publish", json={"from_template": True}
    )
    assert published.status_code == 200, published.text
    assert published.json()["generator"] == "template"
    done = run(settings, fake.kb(), request.id)
    assert done is not None and done.state == "created"
    assert "drafted-by" not in (fake.text(done.kb_ref or "") or "")
    again = client.post(f"/api/kb/adr-requests/{request.id}/publish", json={"from_template": True})
    assert again.status_code == 409


def test_stale_when_the_task_head_moved(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
    generated: list[DraftInputs],
) -> None:
    request_id = drafted(ai_on, demo, panel)

    async def point(db: AsyncSession) -> int:
        draft = await db.scalar(select(KbAdrDraft).where(KbAdrDraft.is_current))
        assert draft is not None
        draft.task_id = "missing-task"
        await db.commit()
        return draft.id

    run_db(ai_on, point)
    # No task row: nothing to compare, not stale.
    url = f"/api/kb/adr-requests/{request_id}/draft"
    assert panel.get(url).json()["stale"] is False

    # Its pull request has another head than the draft was written from.
    add_task(ai_on)
    fetch(ai_on, "UPDATE kb_adr_drafts SET task_id = :t RETURNING 1", t=TASK)
    assert panel.get(url).json()["stale"] is True
    fetch(ai_on, "UPDATE pull_requests SET head_sha = 'abc' RETURNING 1")
    assert panel.get(url).json()["stale"] is False


def test_list_requests_by_state_in_active_projects(
    ai_on: Settings,
    demo: str,  # noqa: F811
    panel: TestClient,
) -> None:
    propose_and_accept(ai_on, demo)
    [request] = requests(ai_on)
    url = "/api/kb/adr-requests?state=awaiting_draft&state=drafted"
    [item] = panel.get(url).json()
    assert item["request"]["id"] == request.id
    assert (item["project_slug"], item["summary"]) == ("demo", "Pool size 8")
    assert "project_name" in item
    assert panel.get("/api/kb/adr-requests?state=created").json() == []
    assert panel.get("/api/kb/adr-requests?state=bogus").status_code == 422

    async def archive(db: AsyncSession) -> None:
        (await db.get_one(Project, demo)).archived_at = NOW

    run_db(ai_on, archive)
    assert panel.get(url).json() == []


def test_ai_status_offers_the_adr_writer_model(panel: TestClient) -> None:
    panel.patch("/api/settings/ai-roles/adr_writer", json={"model": "test-strong"})
    status = panel.get("/api/ai/status").json()
    assert status["adr_model"] == "test-strong"
    assert status["adr_models"] == ["test-orchestrator", "test-strong"]
