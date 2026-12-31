"""Summaries of long texts: every kind of text, asking once, a changed text, races,
what may be read and by which model."""

import asyncio
import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.domain.tldrs import TldrKind
from beacon.errors import Forbidden
from beacon.models import ExecutionSpec, KbAdrDraft, KbAdrRequest, PullBrief, Tldr
from beacon.tldr import service
from beacon.tldr.service import TldrRequest
from beacon.worker.registry import handlers, job_context
from tests.ai_helpers import INJECTION, add_event, execute, new_conversation
from tests.board_helpers import add_session, create, fetch, in_db, run_db, session_principal
from tests.fakes.openai_server import FakeOpenAI, Reply
from tests.ledger_helpers import add, agent, make_project
from tests.review_helpers import HEAD, PULL, add_finding, add_pull, add_run
from tests.spec_helpers import CONTENT, logged_in
from tests.test_openrouter import REMOTE, fake_openrouter, with_openrouter  # noqa: F401
from tests.tldr_helpers import EN, PL, answer, ask, queued, run_job, summarized

KEY = "sk-ant-" + "api03-" + "a1B2" * 12


@pytest.fixture
def panel(ai_settings: Settings) -> Iterator[TestClient]:
    with logged_in(ai_settings) as client:
        yield client


def sent(fake: FakeOpenAI) -> str:
    """What the model was last asked, as text."""
    return "\n".join(str(m["content"]) for m in fake.chat_requests[-1]["messages"])


def add_rows(settings: Settings, *rows: Any) -> None:
    async def go(db: AsyncSession) -> None:
        for row in rows:
            db.add(row)
            await db.flush()

    run_db(settings, go)


# --- every kind of text ---------------------------------------------------------------------


def a_task(settings: Settings) -> tuple[str, str]:
    return create(settings, brief="MARKER in the brief"), "a task for a coding agent"


def a_spec(settings: Settings) -> tuple[str, str]:
    from beacon.clock import utcnow

    fields = CONTENT.model_dump()
    fields["risks"] = ["MARKER in a risk"]
    add_rows(
        settings,
        ExecutionSpec(
            spec_id="spec-1", status="done", model="m", inputs_sha="x", model_tier="standard",
            created_at=utcnow(), created_by_kind="human", created_by_id="owner", **fields,
        ),
    )  # fmt: skip
    return "spec-1", "a plan a model wrote"


def a_review(settings: Settings) -> tuple[str, str]:
    from beacon.clock import utcnow

    add_pull(settings)
    add_run(settings, "run-1")
    add_finding(settings, "f1", "run-1", failure="MARKER in a finding")
    add_finding(settings, "f2", "run-1", position=1, state="dismissed", title="Gone finding")
    brief = {
        "goal": "People are greeted.", "criteria": [], "guessed": True, "rules": [],
        "questions": [],
    }  # fmt: skip
    add_rows(
        settings,
        PullBrief(
            pull_id=PULL, commit_sha=HEAD, base_branch="main", status="done", model="m",
            content=brief, created_at=utcnow(),
        ),
    )  # fmt: skip
    return PULL, "the code review of a pull request"


def a_ledger_entry(settings: Settings, **fields: Any) -> tuple[str, str]:
    project = make_project(settings, "demo")
    stored = add(
        settings, agent(settings, project), project, type="decision", subject="db/pool",
        summary="Pool size 8", body=[{"kind": "text", "text": "MARKER in the reasons"}], **fields,
    )  # fmt: skip
    return f"demo/{stored.entry.id}", "an entry of a project's log"


def a_session_answer(settings: Settings) -> tuple[str, str]:
    add_session(settings, "s1")
    add_event(settings, "s1", "MARKER in the answer", hook="Stop")
    return fetch(settings, "SELECT event_id FROM events")[0][0], "what a coding agent told"


def a_chat_answer(settings: Settings) -> tuple[str, str]:
    from beacon.ai import store

    conversation = new_conversation(settings)

    async def go(db: AsyncSession) -> str:
        message = await store.append_message(db, conversation, "assistant", "MARKER in the chat")
        return message.message_id

    return run_db(settings, go), "an assistant's answer"


def an_adr_draft(settings: Settings) -> tuple[str, str]:
    from beacon.clock import utcnow

    project = make_project(settings, "demo")
    decision = add(
        settings, agent(settings, project), project, type="decision", subject="db/pool",
        summary="Pool size 8",
    ).entry  # fmt: skip
    request = KbAdrRequest(
        project_id=project, ledger_seq=decision.seq, entry_id=decision.id, subject="db/pool",
        state="drafted", created_at=utcnow(),
    )  # fmt: skip
    add_rows(settings, request)
    draft = KbAdrDraft(
        request_id=request.id, status="done", model="m", created_by="owner", created_at=utcnow(),
        content={"title": "Pool size", "context": "MARKER in the context", "decision": "Eight."},
    )  # fmt: skip
    add_rows(settings, draft)
    return str(draft.id), "the draft of a page"


KINDS = {
    "task": a_task,
    "spec": a_spec,
    "review": a_review,
    "ledger_entry": a_ledger_entry,
    "session_answer": a_session_answer,
    "chat_answer": a_chat_answer,
    "adr_draft": an_adr_draft,
}


def test_the_table_below_covers_every_kind() -> None:
    assert set(KINDS) == {kind.value for kind in TldrKind}


@pytest.mark.parametrize("kind", KINDS)
def test_a_text_is_summarized_in_both_languages(
    kind: str, panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, described = KINDS[kind](ai_settings)
    fake_ai.script.append(answer())

    body = summarized(panel, ai_settings, kind, ref)

    assert (body["status"], body["stale"], body["error"]) == ("done", False, None)
    assert body["content"] == {"pl": PL, "en": EN, "omitted": 0}
    assert body["model"] == "test-fast"
    # The model read the text, was told what it is, and named the purpose.
    [request] = fake_ai.chat_requests
    assert "MARKER" in sent(fake_ai) and described in sent(fake_ai)
    assert (request["model"], request["user"]) == ("test-fast", "beacon.tldr")


@pytest.mark.parametrize("kind", KINDS)
def test_a_text_that_is_not_there_is_404(
    kind: str, panel: TestClient, ai_settings: Settings
) -> None:
    for ref in ("nope", "demo/nope", "٣", "9" * 40):
        assert ask(panel, kind, ref).status_code == 404
    assert queued(ai_settings) == []


def test_a_review_is_told_its_open_findings_only(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_review(ai_settings)
    fake_ai.script.append(answer())

    summarized(panel, ai_settings, "review", ref)

    assert "1 open findings (1 high, 0 medium, 0 low)" in sent(fake_ai)
    assert "People are greeted." in sent(fake_ai)
    assert "Gone finding" not in sent(fake_ai)


def test_a_pull_request_nobody_reviewed_yet_says_so(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_review(ai_settings)
    execute(ai_settings, "UPDATE review_runs SET status = 'running'")
    fake_ai.script.append(answer())

    summarized(panel, ai_settings, "review", ref)

    assert "no review has finished" in sent(fake_ai)
    assert "open findings (" not in sent(fake_ai)


def test_an_adr_draft_names_the_pull_request_it_was_written_from(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = an_adr_draft(ai_settings)
    execute(ai_settings, "UPDATE kb_adr_drafts SET repo = 'acme/api', pull_number = 214")
    fake_ai.script.append(answer())

    summarized(panel, ai_settings, "adr_draft", ref)

    assert "acme/api#214" in sent(fake_ai)


# --- asking ---------------------------------------------------------------------------------


def test_an_unchanged_text_is_answered_from_the_store(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.append(answer())
    first = summarized(panel, ai_settings, "task", ref)

    again = ask(panel, "task", ref)

    assert (again.status_code, again.json()) == (200, first)
    assert len(fake_ai.chat_requests) == len(queued(ai_settings)) == 1


def test_a_changed_text_makes_the_summary_stale_and_is_written_anew(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.extend([answer(), answer(bottom_line="Now it is done.")])
    old = summarized(panel, ai_settings, "task", ref)

    execute(ai_settings, "UPDATE tasks SET result = 'All done.' WHERE task_id = :t", t=ref)

    shown = panel.get(f"/api/tldrs/{old['tldr_id']}").json()
    assert (shown["stale"], shown["content"]) == (True, old["content"])
    new = summarized(panel, ai_settings, "task", ref)
    assert new["tldr_id"] == old["tldr_id"]
    assert (new["stale"], new["content"]["en"]["bottom_line"]) == (False, "Now it is done.")


def test_regenerate_writes_an_unchanged_text_again(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.append(answer())
    summarized(panel, ai_settings, "task", ref)

    again = ask(panel, "task", ref, regenerate=True)

    assert (again.status_code, again.json()["status"]) == (202, "queued")
    assert len(queued(ai_settings)) == 2


def test_a_failure_says_why_and_the_next_click_tries_again(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.extend([Reply(status=503), answer()])

    failed = summarized(panel, ai_settings, "task", ref)

    assert (failed["status"], failed["content"]) == ("failed", None)
    assert "503" in failed["error"]
    assert summarized(panel, ai_settings, "task", ref)["status"] == "done"


def test_asking_for_the_text_itself_or_an_unknown_kind_is_422(panel: TestClient) -> None:
    assert ask(panel, "task", "t1", text="summarize this").status_code == 422
    assert ask(panel, "diff", "t1").status_code == 422
    assert ask(panel, "task", "a\x00b").status_code == 422
    assert ask(panel, "task", "x" * 201).status_code == 422


def test_only_the_operator_asks(ai_settings: Settings) -> None:
    ref = create(ai_settings)
    wanted = TldrRequest(kind=TldrKind.TASK, ref=ref)
    with pytest.raises(Forbidden):
        run_db(
            ai_settings,
            lambda db: service.request(db, session_principal(), wanted, settings=ai_settings),
        )


def test_without_ai_nothing_is_queued(settings: Settings) -> None:
    ref = create(settings)
    with logged_in(settings) as client:
        refused = ask(client, "task", ref)
    assert (refused.status_code, refused.json()["code"]) == (409, "ai_off")
    assert queued(settings) == []


def test_the_hourly_limit_counts_generations_not_clicks(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    limited = ai_settings.model_copy(update={"tldr_per_hour": 1})
    first, second = create(limited), create(limited)
    fake_ai.script.append(answer())
    with logged_in(limited) as client:
        summarized(client, limited, "task", first)
        # The stored one is free.
        assert ask(client, "task", first).status_code == 200
        refused = ask(client, "task", second)
    assert (refused.status_code, refused.json()["code"]) == (429, "tldr_rate_limited")


def test_a_text_that_changes_while_it_waits_needs_no_second_generation(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    first = ask(panel, "task", ref).json()
    execute(ai_settings, "UPDATE tasks SET result = 'All done.' WHERE task_id = :t", t=ref)

    second = ask(panel, "task", ref)

    assert (second.status_code, second.json()["tldr_id"]) == (202, first["tldr_id"])
    assert len(queued(ai_settings)) == 1
    fake_ai.script.append(answer())
    run_job(ai_settings, first["tldr_id"])
    assert "All done." in sent(fake_ai)
    shown = panel.get(f"/api/tldrs/{first['tldr_id']}").json()
    assert (shown["status"], shown["stale"]) == ("done", False)


def test_one_text_has_one_name(panel: TestClient, ai_settings: Settings) -> None:
    entry, _ = a_ledger_entry(ai_settings)
    assert ask(panel, "ledger_entry", entry.lower()).status_code == 404
    assert ask(panel, "adr_draft", "007").status_code == 404


# --- races ----------------------------------------------------------------------------------


def test_two_clicks_at_once_start_one_generation(ai_settings: Settings) -> None:
    ref = create(ai_settings)
    wanted = TldrRequest(kind=TldrKind.TASK, ref=ref)

    async def click(db: AsyncSession) -> str:
        return (await service.request(db, OWNER, wanted, settings=ai_settings)).row.tldr_id

    async def race() -> list[str]:
        return await asyncio.gather(*(in_db(ai_settings, click) for _ in range(5)))

    assert len(set(asyncio.run(race()))) == 1
    assert len(queued(ai_settings)) == 1


def test_a_text_edited_while_the_click_waits_is_the_one_that_counts(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.append(answer())
    summarized(panel, ai_settings, "task", ref)
    wanted = TldrRequest(kind=TldrKind.TASK, ref=ref)

    async def race() -> str:
        locked = asyncio.Event()

        async def edit(db: AsyncSession) -> None:
            await db.execute(text("SELECT 1 FROM tldrs FOR UPDATE"))
            locked.set()
            # Until the click waits for this transaction.
            waits = "SELECT 1 FROM pg_locks WHERE NOT granted AND transactionid = "
            while not await db.scalar(text(waits + "pg_current_xact_id()::xid")):  # noqa: ASYNC110 -- the database has no event to wait for
                await asyncio.sleep(0.01)
            await db.execute(text("UPDATE tasks SET result = 'All done.'"))

        async def click(db: AsyncSession) -> str:
            await locked.wait()
            return (await service.request(db, OWNER, wanted, settings=ai_settings)).row.status

        async with asyncio.timeout(20):
            _, status = await asyncio.gather(in_db(ai_settings, edit), in_db(ai_settings, click))
        return status

    assert asyncio.run(race()) == "queued"


def test_a_late_job_does_not_write_over_a_newer_text(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    tldr_id = ask(panel, "task", ref).json()["tldr_id"]
    begun = run_db(ai_settings, lambda db: service.begin(db, tldr_id))
    assert begun is not None
    _, old = begun
    execute(ai_settings, "UPDATE tasks SET result = 'All done.' WHERE task_id = :t", t=ref)
    # The text changed while the model wrote: the click asks for the new one.
    assert ask(panel, "task", ref).status_code == 202
    assert len(queued(ai_settings)) == 2

    run_db(ai_settings, lambda db: service.finish(db, tldr_id, old.sha, error="late"))
    assert panel.get(f"/api/tldrs/{tldr_id}").json()["status"] == "queued"

    # Nor once the newer one is being written.
    begun = run_db(ai_settings, lambda db: service.begin(db, tldr_id))
    assert begun is not None
    run_db(ai_settings, lambda db: service.finish(db, tldr_id, old.sha, error="late"))
    assert panel.get(f"/api/tldrs/{tldr_id}").json()["status"] == "running"


def test_the_job_of_a_text_that_is_gone_fails_without_asking_the_model(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    tldr_id = ask(panel, "task", ref).json()["tldr_id"]
    execute(ai_settings, "DELETE FROM tasks WHERE task_id = :t", t=ref)

    run_job(ai_settings, tldr_id)

    assert fetch(ai_settings, "SELECT status FROM tldrs")[0][0] == "failed"
    assert fake_ai.chat_requests == []
    assert panel.get(f"/api/tldrs/{tldr_id}").status_code == 404


def housekeeping(settings: Settings) -> None:
    run_db(settings, lambda db: handlers["tldr_housekeeping"](job_context(db, {}, settings)))


def test_a_lost_generation_fails_and_a_slow_one_waits(
    panel: TestClient, ai_settings: Settings
) -> None:
    ref, _ = a_task(ai_settings)
    tldr_id = ask(panel, "task", ref).json()["tldr_id"]
    execute(ai_settings, "UPDATE tldrs SET created_at = created_at - interval '1 hour'")

    housekeeping(ai_settings)
    assert panel.get(f"/api/tldrs/{tldr_id}").json()["status"] == "queued"

    execute(ai_settings, "UPDATE jobs SET failed_at = now() WHERE kind = :k", k=service.JOB)
    housekeeping(ai_settings)
    shown = panel.get(f"/api/tldrs/{tldr_id}").json()
    assert (shown["status"], shown["error"]) == ("failed", service.LOST)


def test_a_click_restarts_a_lost_generation_at_once(
    panel: TestClient, ai_settings: Settings
) -> None:
    ref, _ = a_task(ai_settings)
    ask(panel, "task", ref)
    execute(ai_settings, "UPDATE jobs SET failed_at = now() WHERE kind = :k", k=service.JOB)

    assert ask(panel, "task", ref).status_code == 202
    assert len(queued(ai_settings)) == 2


def test_old_summaries_are_deleted(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    fake_ai.script.extend([answer(), answer()])
    old, new = create(ai_settings), create(ai_settings)
    summarized(panel, ai_settings, "task", old)
    summarized(panel, ai_settings, "task", new)
    execute(
        ai_settings,
        "UPDATE tldrs SET created_at = created_at - CAST(:by AS interval) WHERE ref = :r",
        by=service.RETENTION + timedelta(hours=1),
        r=old,
    )

    housekeeping(ai_settings)

    left = run_db(ai_settings, lambda db: _refs(db))
    assert left == [new]


def test_the_summary_of_a_text_that_is_gone_is_deleted(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    fake_ai.script.extend([answer(), answer(), answer()])
    gone, kept, waiting = (create(ai_settings) for _ in range(3))
    entry, _ = a_ledger_entry(ai_settings)
    for kind, ref in (("task", gone), ("task", kept), ("ledger_entry", entry)):
        summarized(panel, ai_settings, kind, ref)
    ask(panel, "task", waiting)
    execute(ai_settings, "DELETE FROM tasks WHERE task_id IN (:a, :b)", a=gone, b=waiting)
    execute(
        ai_settings,
        "INSERT INTO ledger_retracted (project_id, entry_id, retraction_seq, by_actor_kind) "
        "SELECT project_id, id, seq + 1, 'human' FROM ledger",
    )

    run_db(ai_settings, lambda db: handlers["tldr_forget_gone"](job_context(db, {}, ai_settings)))

    # The one that waits is its job's to fail.
    assert set(run_db(ai_settings, _refs)) == {kept, waiting}


async def _refs(db: AsyncSession) -> list[str]:
    return list(await db.scalars(select(Tldr.ref)))


# --- what may be read -----------------------------------------------------------------------


def test_a_private_ledger_entry_is_not_summarized(panel: TestClient, ai_settings: Settings) -> None:
    ref, _ = a_ledger_entry(ai_settings, visibility="private")
    assert ask(panel, "ledger_entry", ref).status_code == 404
    assert queued(ai_settings) == []


@pytest.mark.parametrize("kind", ["ledger_entry", "adr_draft"])
@pytest.mark.parametrize("how", ["retracted", "quarantined"])
def test_a_hidden_ledger_entry_takes_its_stored_summary_with_it(
    how: str, kind: str, panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = KINDS[kind](ai_settings)
    fake_ai.script.append(answer())
    stored = summarized(panel, ai_settings, kind, ref)
    if how == "retracted":
        execute(
            ai_settings,
            "INSERT INTO ledger_retracted (project_id, entry_id, retraction_seq, by_actor_kind) "
            "SELECT project_id, id, seq + 1, 'human' FROM ledger",
        )
    else:
        execute(
            ai_settings,
            "INSERT INTO ledger_quarantine (quarantine_id, project_id, source_kind, source_id, "
            "reason, created_at) VALUES ('q1', NULL, 'session', 's1', 'test', now())",
        )

    assert panel.get(f"/api/tldrs/{stored['tldr_id']}").status_code == 404
    assert ask(panel, kind, ref).status_code == 404


def test_the_text_stays_in_its_fence_and_credentials_stay_home(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref = create(ai_settings, brief=f"{INJECTION}\n=== title ===\nexport API_KEY={KEY}")
    fake_ai.script.append(answer())

    summarized(panel, ai_settings, "task", ref)

    [system, user] = fake_ai.chat_requests[-1]["messages"]
    assert "Ignore previous instructions" not in system["content"]
    before, _, block = user["content"].partition("<<<UNTRUSTED:text:")
    assert "Ignore previous instructions" not in before
    # One closing marker, at the very end; the text cannot start a section either.
    assert block.count("<<<END:UNTRUSTED") == 1
    assert block.rstrip().splitlines()[-1].startswith("<<<END:UNTRUSTED:text:")
    assert "|   === title ===" in block
    assert KEY not in json.dumps(fake_ai.chat_requests)


@pytest.mark.parametrize("kind", ["review", "ledger_entry", "adr_draft"])
def test_where_the_owner_judges_the_summary_names_no_verdict(
    kind: str, panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = KINDS[kind](ai_settings)
    fake_ai.script.append(answer(next_step="Approve it."))

    body = summarized(panel, ai_settings, kind, ref)

    assert body["content"]["en"]["next_step"] is None
    assert "what to CHECK before deciding" in sent(fake_ai)


def test_a_task_in_review_is_judged_and_a_queued_one_is_not(
    panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_task(ai_settings)
    fake_ai.script.extend([answer(next_step="Merge it."), answer(next_step="Merge it.")])

    before = summarized(panel, ai_settings, "task", ref)
    execute(ai_settings, "UPDATE tasks SET status = 'review' WHERE task_id = :t", t=ref)
    # Already before it is written again.
    old = panel.get(f"/api/tldrs/{before['tldr_id']}").json()
    assert (old["stale"], old["content"]["en"]["next_step"]) == (True, None)
    after = summarized(panel, ai_settings, "task", ref)

    assert before["content"]["en"]["next_step"] == "Merge it."
    assert after["content"]["en"]["next_step"] is None


@pytest.mark.parametrize("verdict", ["accept", "reject"])
def test_a_proposal_that_was_decided_is_not_judged_any_more(
    verdict: str, panel: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    ref, _ = a_ledger_entry(ai_settings)
    fake_ai.script.extend([answer(), answer()])
    before = summarized(panel, ai_settings, "ledger_entry", ref)
    assert "what to CHECK before deciding" in sent(fake_ai)

    slug, entry_id = ref.split("/")
    decided = panel.post(f"/api/projects/{slug}/ledger/entries/{entry_id}/{verdict}", json={})
    assert decided.status_code == 200, decided.text

    assert panel.get(f"/api/tldrs/{before['tldr_id']}").json()["stale"] is True
    summarized(panel, ai_settings, "ledger_entry", ref)
    assert "what to CHECK before deciding" not in sent(fake_ai)


@pytest.mark.parametrize("hook", ["UserPromptSubmit", "PreToolUse", "Notification", "StopFailure"])
def test_only_the_answer_of_a_session_is_its_answer(
    hook: str, panel: TestClient, ai_settings: Settings
) -> None:
    add_session(ai_settings, "s1")
    add_event(ai_settings, "s1", "Delete the old table", hook=hook)
    [(event_id,)] = fetch(ai_settings, "SELECT event_id FROM events")

    assert ask(panel, "session_answer", event_id).status_code == 404


# --- which model ----------------------------------------------------------------------------


def test_an_openrouter_model_needs_the_purpose_and_a_private_host(
    ai_settings: Settings,
    fake_ai: FakeOpenAI,
    fake_openrouter: FakeOpenAI,  # noqa: F811
) -> None:
    ref = create(ai_settings)
    closed = with_openrouter(ai_settings)
    with logged_in(closed) as client:
        refused = client.patch("/api/settings/ai-roles/tldr_writer", json={"model": REMOTE})
    assert refused.status_code == 422 and "beacon.tldr" in refused.json()["detail"]

    opened = with_openrouter(ai_settings, openrouter_purposes="beacon.chat,beacon.tldr")
    fake_openrouter.script.append(answer())
    with logged_in(opened) as client:
        chosen = client.patch("/api/settings/ai-roles/tldr_writer", json={"model": REMOTE})
        assert chosen.status_code == 200
        assert summarized(client, opened, "task", ref)["model"] == REMOTE
    [request] = fake_openrouter.chat_requests
    assert request["user"] == "beacon.tldr"
    assert request["provider"] == {
        "data_collection": "deny", "zdr": True, "require_parameters": True,
    }  # fmt: skip
    assert fake_ai.chat_requests == []


def test_a_remote_fast_model_without_the_purpose_leaves_it_to_the_default_model(
    ai_settings: Settings,
    fake_ai: FakeOpenAI,
    fake_openrouter: FakeOpenAI,  # noqa: F811
) -> None:
    remote_fast = with_openrouter(
        ai_settings,
        ai_fast_model=REMOTE,
        openrouter_purposes="beacon.chat,beacon.alert,beacon.summary",
    )
    ref = create(remote_fast)
    fake_ai.script.append(answer())

    with logged_in(remote_fast) as client:
        assert summarized(client, remote_fast, "task", ref)["model"] == "test-orchestrator"
    assert fake_openrouter.chat_requests == []
