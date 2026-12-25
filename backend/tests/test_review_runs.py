"""Model reviews of a task's pull request: ``POST .../review/model-run``
queues a run, and the chain of ``review_model_run`` jobs reviews one changed
file per step, then the whole pull request. Never a real model or GitHub:
the fake servers."""

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from beacon.ai import budget
from beacon.ai import client as ai_client
from beacon.config import Settings
from beacon.github.client import GitHubClient
from beacon.llm import export
from beacon.review_model import client as review_client
from beacon.review_model.answer import MALFORMED
from beacon.review_model.client import ReviewModelClient
from beacon.review_model.review import TokenBudget, unit_room
from beacon.reviews import jobs
from beacon.reviews.run_rows import CONTEXT_MISSING
from beacon.reviews.service import PULL_MERGED
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, run_db
from tests.fakes.fake_phoenix import FakePhoenix
from tests.fakes.github_server import FakeFile, FakeGitHub, FakePull, make_key_pair
from tests.fakes.openai_server import FakeOpenAI, Reply
from tests.review_helpers import (
    APP_SOURCE,
    HEAD,
    REVIEW_MODEL,
    SLUG,
    TASK,
    add_project,
    add_task,
    audit_actions,
    github_on,
    open_pull,
    panel,
    repo_archive,
    review_ai_on,
)

URL = f"/api/tasks/{TASK}/review/model-run"
GUIDELINES = "Every public function has a docstring."
UTIL_PATCH = "@@ -0,0 +1,2 @@\n+def shout(text):\n+    return text.upper()"
UTIL_SOURCE = "def shout(text):\n    return text.upper()\n"
NOT_REVIEWED = "Not reviewed (no readable diff or no room for it): logo.png."


@pytest.fixture
def key_pair() -> tuple[bytes, bytes]:
    return make_key_pair()


@pytest.fixture
def fake(key_pair: tuple[bytes, bytes]) -> FakeGitHub:
    fake = FakeGitHub(public_key=key_pair[1])
    fake.repo(SLUG)
    return fake


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> FakeOpenAI:
    fake = FakeOpenAI(models=[REVIEW_MODEL])
    monkeypatch.setattr(review_client, "transport", fake.transport())
    return fake


@pytest.fixture
def on(
    settings: Settings,
    key_pair: tuple[bytes, bytes],
    tmp_path: Path,
    fake: FakeGitHub,
    fake_model: FakeOpenAI,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    """GitHub and the review model on, against the fakes, for the job too."""
    configured = review_ai_on(github_on(settings, key_pair, tmp_path))
    monkeypatch.setattr(
        jobs, "shared_github", lambda s: GitHubClient(s, transport=fake.transport())
    )
    monkeypatch.setattr(jobs, "shared_model", lambda s: ReviewModelClient(s))
    return configured


@pytest.fixture
def pull(fake: FakeGitHub) -> FakePull:
    """The task's pull request, and the repository at its head."""
    pull = open_pull(fake)
    fake.repo(SLUG).tarballs[HEAD] = repo_archive(
        {"src/app.py": APP_SOURCE, "src/util.py": UTIL_SOURCE, "README.md": "widgets\n"}
    )
    return pull


@pytest.fixture
def client(on: Settings, fake: FakeGitHub, pull: FakePull) -> Iterator[TestClient]:
    add_task(on, project_id=add_project(on, GUIDELINES))
    with panel(on, fake) as client:
        yield client


def add_util(fake: FakeGitHub, pull: FakePull) -> None:
    """A second changed file the model can review."""
    util = FakeFile("src/util.py", status="added", additions=2, deletions=0, patch=UTIL_PATCH)
    fake.repo(SLUG).files[pull.number].append(util)


def run_rows(settings: Settings) -> list[Any]:
    return fetch(
        settings,
        "SELECT run_id, status, model, commit_sha, summary, verdict, plan, error, comment_count, "
        "units_total, units_done, unverified_count, repeat_count, created_at, started_at, "
        "finished_at FROM review_runs ORDER BY created_at",
    )


def draft_rows(settings: Settings) -> list[Any]:
    return fetch(
        settings,
        "SELECT author_kind, commit_sha, path, line, side, body, state, evidence "
        "FROM review_comments ORDER BY path, line",
    )


def start(client: TestClient) -> dict[str, Any]:
    response = client.post(URL)
    assert response.status_code == 201, response.text
    run: dict[str, Any] = response.json()
    return run


def queued_steps(settings: Settings) -> list[dict[str, Any]]:
    rows = fetch(
        settings, "SELECT payload FROM jobs WHERE kind = :kind ORDER BY id", kind=jobs.RUN_JOB
    )
    return [row.payload for row in rows]


def run_step(settings: Settings, number: int) -> None:
    """Run the job of step ``number``, as the worker would."""
    payload = queued_steps(settings)[number]
    run_db(settings, lambda db: handlers[jobs.RUN_JOB](job_context(db, payload, settings)))


def run_chain(settings: Settings) -> None:
    """Run every job of the chain, each step queueing the next."""
    done = 0
    while done < len(queued_steps(settings)):
        run_step(settings, done)
        done += 1


def answer(summary: str, comments: list[dict[str, Any]], **extra: Any) -> Reply:
    return Reply(content=json.dumps({"summary": summary, "comments": comments, **extra}))


def on_app(line: int, body: str, evidence: str) -> dict[str, Any]:
    return {
        "path": "src/app.py",
        "line": line,
        "side": "RIGHT",
        "body": body,
        "evidence": [evidence],
    }


def on_util(line: int, body: str, evidence: str) -> dict[str, Any]:
    return {
        "path": "src/util.py",
        "line": line,
        "side": "RIGHT",
        "body": body,
        "evidence": [evidence],
    }


NAMING = on_app(11, "Name it greeting_line.", 'message = f"{greeting}, {name}"')


# --- queueing ---------------------------------------------------------------------------


def test_a_model_run_is_queued_with_its_first_step(client: TestClient, on: Settings) -> None:
    run = start(client)

    assert run["status"] == "queued"
    assert (run["model"], run["commit_sha"]) == (REVIEW_MODEL, HEAD)
    assert (run["units_total"], run["units_done"]) == (None, 0)
    (row,) = run_rows(on)
    assert (row.run_id, row.status) == (run["run_id"], "queued")
    assert queued_steps(on) == [{"run_id": run["run_id"], "step": 0}]
    assert "review.model_run" in audit_actions(on)
    assert [r["run_id"] for r in client.get(f"/api/tasks/{TASK}/review").json()["runs"]] == [
        run["run_id"]
    ]


BIG = "review-big"


@pytest.fixture
def two_models(
    on: Settings, fake: FakeGitHub, pull: FakePull, fake_model: FakeOpenAI
) -> Iterator[tuple[TestClient, Settings]]:
    """A review endpoint with a second model (BEACON_REVIEW_AI_MODELS)."""
    settings = on.model_copy(update={"review_ai_models": BIG})
    fake_model.models.append(BIG)
    add_task(settings, project_id=add_project(settings, GUIDELINES))
    with panel(settings, fake) as client:
        yield client, settings


def test_every_step_of_a_run_asks_the_model_picked_for_it(
    two_models: tuple[TestClient, Settings], fake_model: FakeOpenAI
) -> None:
    client, settings = two_models
    response = client.post(URL, json={"model": BIG})
    assert response.status_code == 201, response.text
    assert response.json()["model"] == BIG
    fake_model.script.extend([answer("app.", []), answer("Fine.", [])])

    run_chain(settings)

    assert [r["model"] for r in fake_model.chat_requests] == [BIG, BIG]
    assert [row.status for row in run_rows(settings)] == ["done"]


def test_a_run_keeps_the_reviewer_role_model_it_started_with(
    two_models: tuple[TestClient, Settings], fake_model: FakeOpenAI
) -> None:
    client, settings = two_models
    assert client.patch("/api/settings/ai-roles/reviewer", json={"model": BIG}).status_code == 200
    assert client.get(f"/api/tasks/{TASK}/review").json()["model_review"]["model"] == BIG
    run = start(client)
    # Changed back while the run is queued: the run still asks the model it started with.
    client.patch("/api/settings/ai-roles/reviewer", json={"model": None})
    fake_model.script.extend([answer("app.", []), answer("Fine.", [])])

    run_chain(settings)

    assert run["model"] == BIG
    assert [r["model"] for r in fake_model.chat_requests] == [BIG, BIG]


def test_a_model_the_review_endpoint_does_not_offer_is_422(
    two_models: tuple[TestClient, Settings],
) -> None:
    client, settings = two_models

    response = client.post(URL, json={"model": "test-orchestrator"})

    assert (response.status_code, response.json()["code"]) == (422, "unknown_model")
    assert run_rows(settings) == []


REMOTE = "vendor/review-remote"


@pytest.fixture
def fake_openrouter(monkeypatch: pytest.MonkeyPatch) -> FakeOpenAI:
    fake = FakeOpenAI(models=[REMOTE])
    monkeypatch.setattr(ai_client, "openrouter_transport", fake.transport())
    return fake


def with_openrouter(settings: Settings, purposes: str) -> Settings:
    return settings.model_copy(
        update={
            "openrouter_api_key": SecretStr("sk-or-test"),
            "openrouter_models": REMOTE,
            "openrouter_purposes": purposes,
            "openrouter_base_url": "http://openrouter.test/v1",
        }
    )


def test_a_run_on_an_openrouter_model_sends_the_review_there_and_nowhere_else(
    on: Settings,
    fake: FakeGitHub,
    pull: FakePull,
    fake_model: FakeOpenAI,
    fake_openrouter: FakeOpenAI,
) -> None:
    settings = with_openrouter(on, "beacon.chat,beacon.review")
    add_task(settings, project_id=add_project(settings, GUIDELINES))
    with panel(settings, fake) as client:
        offered = client.get(f"/api/tasks/{TASK}/review").json()["model_review"]
        response = client.post(URL, json={"model": REMOTE})
    assert (offered["models"], offered["remote_models"]) == ([REVIEW_MODEL, REMOTE], [REMOTE])
    assert response.status_code == 201, response.text
    fake_openrouter.script.extend([answer("app.", [NAMING]), answer("Fine.", [])])

    run_chain(settings)

    assert fake_model.chat_requests == []
    sent = [(r["model"], r["user"], r["reasoning"]) for r in fake_openrouter.chat_requests]
    assert sent == [(REMOTE, "beacon.review", {"effort": "low"})] * 2
    (row,) = run_rows(settings)
    assert (row.status, row.model, row.comment_count) == ("done", REMOTE, 1)


@pytest.mark.parametrize("cut_off", [False, True], ids=["done", "cut-off"])
def test_a_run_on_an_openrouter_model_is_one_trace_with_its_outcome(
    on: Settings,
    fake: FakeGitHub,
    pull: FakePull,
    fake_openrouter: FakeOpenAI,
    monkeypatch: pytest.MonkeyPatch,
    cut_off: bool,
) -> None:
    phoenix = FakePhoenix()
    monkeypatch.setattr(export, "transport", phoenix.transport())
    settings = with_openrouter(on, "beacon.review").model_copy(
        update={"phoenix_url": "http://phoenix.test", "phoenix_export_openrouter": True}
    )
    model = ReviewModelClient(settings)
    monkeypatch.setattr(jobs, "shared_model", lambda s: model)
    add_task(settings, project_id=add_project(settings, GUIDELINES))
    with panel(settings, fake) as client:
        assert client.post(URL, json={"model": REMOTE}).status_code == 201
    last = Reply(finish_reason="length") if cut_off else answer("Fine.", [], verdict="merge")
    fake_openrouter.script.extend([answer("app.", [NAMING]), last])

    async def step(db: Any, number: int) -> None:
        await handlers[jobs.RUN_JOB](job_context(db, queued[number], settings))
        # Waits for the spans in flight, as the worker's shutdown does.
        await model.close()

    for number in range(2):
        queued = queued_steps(settings)
        run_db(settings, lambda db, number=number: step(db, number))

    spans = [span for _, span in phoenix.created]
    assert len({span["context"]["trace_id"] for span in spans}) == 1
    (root,) = [span for span in spans if span["span_kind"] == "CHAIN"]
    calls = [span for span in spans if span["span_kind"] == "LLM"]
    assert [call["parent_id"] for call in calls] == [root["context"]["span_id"]] * 2
    (row,) = run_rows(settings)
    facts = root["attributes"]
    assert (facts["metadata.repo"], facts["metadata.commit"]) == (f"github.com/{SLUG}", HEAD)
    assert facts["metadata.comments"] == 1
    if cut_off:
        assert (root["status_code"], root["status_message"]) == ("ERROR", row.error)
        assert "metadata.verdict" not in facts
    else:
        assert root["status_code"] == "OK"
        assert (facts["metadata.verdict"], facts["output.value"]) == ("merge", row.summary)


def test_an_openrouter_model_is_refused_unless_beacon_review_is_allowed(
    on: Settings, fake: FakeGitHub, pull: FakePull, fake_openrouter: FakeOpenAI
) -> None:
    settings = with_openrouter(on, "beacon.chat")
    add_task(settings, project_id=add_project(settings, GUIDELINES))
    with panel(settings, fake) as client:
        assert client.get(f"/api/tasks/{TASK}/review").json()["model_review"]["models"] == [
            REVIEW_MODEL
        ]
        response = client.post(URL, json={"model": REMOTE})

    assert (response.status_code, response.json()["code"]) == (422, "unknown_model")
    assert run_rows(settings) == []
    assert fake_openrouter.chat_requests == []


def test_a_second_run_while_one_is_open_is_409(client: TestClient, on: Settings) -> None:
    start(client)

    response = client.post(URL)

    assert response.status_code == 409
    assert response.json()["code"] == "run_open"
    assert len(run_rows(on)) == 1


def backdate(settings: Settings, run_id: str, *, created: timedelta, progress: timedelta) -> None:
    fetch(
        settings,
        "UPDATE review_runs SET status = 'running', "
        "created_at = now() - CAST(:created AS interval), "
        "started_at = now() - CAST(:progress AS interval) WHERE run_id = :id RETURNING 1",
        created=created,
        progress=progress,
        id=run_id,
    )


def test_a_run_without_progress_for_too_long_does_not_block_the_next(
    client: TestClient, on: Settings
) -> None:
    stuck = start(client)
    late = jobs.STALE_AFTER + timedelta(minutes=1)
    backdate(on, stuck["run_id"], created=late, progress=late)

    fresh = start(client)

    statuses = {row.run_id: (row.status, row.error) for row in run_rows(on)}
    assert statuses[fresh["run_id"]] == ("queued", None)
    assert statuses[stuck["run_id"]][0] == "failed"


def test_a_long_run_that_still_progresses_is_not_given_up(client: TestClient, on: Settings) -> None:
    # Many files: started long ago, but its latest step began minutes ago.
    long = start(client)
    backdate(on, long["run_id"], created=jobs.STALE_AFTER * 3, progress=timedelta(minutes=5))

    response = client.post(URL)

    assert response.status_code == 409
    assert [row.status for row in run_rows(on)] == ["running"]


def test_with_the_review_model_off_a_run_is_409(
    settings: Settings, key_pair: tuple[bytes, bytes], tmp_path: Path, fake: FakeGitHub
) -> None:
    gh = github_on(settings, key_pair, tmp_path)
    open_pull(fake)
    add_task(gh)

    with panel(gh, fake) as client:
        response = client.post(URL)

    assert response.status_code == 409
    assert response.json()["code"] == "review_model_off"
    assert run_rows(gh) == []
    assert fetch(gh, "SELECT count(*) FROM jobs")[0][0] == 0


def test_without_a_pull_request_a_run_is_409(on: Settings, fake: FakeGitHub) -> None:
    add_task(on, pr_number=None)

    with panel(on, fake) as client:
        response = client.post(URL)

    assert response.status_code == 409
    assert response.json()["code"] == "no_pull_request"
    assert run_rows(on) == []


# --- the chain of jobs ------------------------------------------------------------------


def test_the_first_step_pins_the_run_reviews_one_file_and_queues_the_next(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    run = start(client)
    fake_model.script.append(answer("app: the greeting is printed.", [NAMING]))

    run_step(on, 0)

    (row,) = run_rows(on)
    assert (row.status, row.commit_sha, row.units_total, row.units_done) == (
        "running",
        HEAD,
        3,  # two files and the whole pull request
        1,
    )
    assert row.comment_count == 1
    assert [tuple(d) for d in draft_rows(on)] == [
        (
            "reviewer_model",
            HEAD,
            "src/app.py",
            11,
            "RIGHT",
            "Name it greeting_line.",
            "draft",
            'message = f"{greeting}, {name}"',
        )
    ]
    assert queued_steps(on)[1] == {"run_id": run["run_id"], "step": 1}
    page_run = client.get(f"/api/tasks/{TASK}/review").json()["runs"][0]
    assert (page_run["units_total"], page_run["units_done"]) == (3, 1)
    # The steps' notes for the last one are not a summary to show.
    assert page_run["summary"] is None


def test_the_chain_reviews_each_file_then_consolidates_the_pull_request(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    start(client)
    invented = on_app(12, "print is shadowed by an import.", "from builtins import print")
    repeated = on_util(1, "Name it greeting_line.", "def shout(text):")
    across = on_util(2, "greet() should shout too.", "print(message)")
    fake_model.script.extend(
        [
            answer("app: the greeting is printed.", [NAMING, invented]),
            answer("util: shouting.", [repeated]),
            answer("Fine overall.", [across], duplicates=[2]),
        ]
    )

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.error, row.units_total, row.units_done) == ("done", None, 3, 3)
    assert row.comment_count == 2
    # What the review could not do is counted, not written into the summary.
    assert row.summary == f"Fine overall.\n\n{NOT_REVIEWED}"
    assert (row.unverified_count, row.repeat_count) == (1, 1)
    assert row.started_at is not None and row.finished_at is not None
    assert [(d.path, d.line, d.body, d.state, d.evidence) for d in draft_rows(on)] == [
        ("src/app.py", 11, "Name it greeting_line.", "draft", 'message = f"{greeting}, {name}"'),
        ("src/util.py", 1, "Name it greeting_line.", "discarded", "def shout(text):"),
        ("src/util.py", 2, "greet() should shout too.", "draft", "print(message)"),
    ]
    assert {d.commit_sha for d in draft_rows(on)} == {HEAD}
    assert [step["step"] for step in queued_steps(on)] == [0, 1, 2]
    # Each call read the guidelines of the task's project; each file came
    # with the code around it.
    systems = [request["messages"][0]["content"] for request in fake_model.chat_requests]
    assert len(systems) == 3
    assert all(GUIDELINES in system for system in systems)
    first_user = fake_model.chat_requests[0]["messages"][1]["content"]
    assert "=== file after the change: src/app.py ===" in first_user
    assert "\n3| import logging\n" in first_user
    page = client.get(f"/api/tasks/{TASK}/review").json()
    assert page["runs"][0]["summary"] == row.summary
    assert (page["runs"][0]["unverified_count"], page["runs"][0]["repeat_count"]) == (1, 1)
    assert [(c["body"], c["evidence"]) for c in page["comments"]] == [
        ("Name it greeting_line.", 'message = f"{greeting}, {name}"'),
        ("greet() should shout too.", "print(message)"),
    ]


def test_a_findings_title_is_stored_and_an_untitled_one_falls_back_to_its_first_sentence(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    titled = NAMING | {"title": "Unclear variable name"}
    # A draft from before titles reads like one the model gave none.
    untitled = on_app(12, "Log it instead. Print goes to nowhere.", "print(message)")
    fake_model.script.extend([answer("app.", [titled, untitled]), answer("Fine.", [])])
    run_chain(on)
    own = {"path": "src/app.py", "line": 10, "side": "RIGHT", "body": "Why hello? Explain."}
    assert client.post(f"/api/tasks/{TASK}/review/comments", json=own).status_code == 201

    page = client.get(f"/api/tasks/{TASK}/review").json()

    assert sorted((c["line"], c["title"]) for c in page["comments"]) == [
        # The operator's own draft is not a finding: no title.
        (10, None),
        (11, "Unclear variable name"),
        (12, "Log it instead."),
    ]
    stored = fetch(on, "SELECT line, title FROM review_comments ORDER BY line")
    assert [(row.line, row.title) for row in stored] == [
        (10, None),
        (11, "Unclear variable name"),
        (12, None),
    ]


def run_status_in_activity(client: TestClient) -> str:
    status: str = client.get(f"/api/tasks/{TASK}/review/activity").json()["runs"][0]["status"]
    return status


def test_a_done_run_on_a_commit_older_than_the_head_is_reported_superseded(
    client: TestClient, on: Settings, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    start(client)
    fake_model.script.extend([answer("app.", []), answer("Fine.", [])])
    run_chain(on)
    assert (run_page(client)["status"], run_status_in_activity(client)) == ("done", "done")

    pull.head_sha = "c" * 40

    # The page reads the head from GitHub (and stores it on the task); the
    # activity judges against the head the task last saw.
    assert run_page(client)["status"] == "superseded"
    assert run_status_in_activity(client) == "superseded"
    # Reported, never stored.
    assert run_rows(on)[0].status == "done"


def test_a_failed_run_on_an_older_commit_stays_failed(
    client: TestClient, on: Settings, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    start(client)
    fake_model.down = True
    run_chain(on)

    pull.head_sha = "c" * 40

    assert run_page(client)["status"] == "failed"


def test_a_finished_run_replaces_the_untouched_drafts_of_earlier_runs(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    printed = on_app(12, "Log it instead.", "print(message)")
    # The first run drafts two comments on the file, then fails at the summary.
    start(client)
    fake_model.script.append(answer("app: the greeting is printed.", [NAMING, printed]))
    run_step(on, 0)
    fake_model.down = True
    run_step(on, 1)
    assert [row.status for row in run_rows(on)] == ["failed"]
    # The operator rewrites one of them and writes one of their own.
    url = f"/api/tasks/{TASK}/review/comments"
    (rewritten,) = [
        c for c in client.get(f"/api/tasks/{TASK}/review").json()["comments"] if c["line"] == 12
    ]
    assert client.patch(f"{url}/{rewritten['comment_id']}", json={"body": "Use LOG."}).is_success
    own = {"path": "src/app.py", "line": 10, "side": "RIGHT", "body": "Why hello?"}
    assert client.post(url, json=own).status_code == 201

    fake_model.down = False
    start(client)
    fake_model.script.extend([answer("app: again.", [NAMING]), answer("Fine.", [])])
    run_chain(on)

    assert [row.status for row in run_rows(on)] == ["failed", "done"]
    assert sorted((d.author_kind, d.line, d.body, d.state) for d in draft_rows(on)) == [
        ("human", 10, "Why hello?", "draft"),
        # The first run's untouched draft gave way to the second run's.
        ("reviewer_model", 11, "Name it greeting_line.", "discarded"),
        ("reviewer_model", 11, "Name it greeting_line.", "draft"),
        # Rewritten by the operator: theirs now, kept.
        ("reviewer_model", 12, "Use LOG.", "draft"),
    ]


def test_a_pull_request_merged_since_the_last_poll_fails_the_run_before_any_model_call(
    client: TestClient, on: Settings, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    run = start(client)  # the task still stores the pull request as open
    pull.merged = True

    run_step(on, 0)

    (row,) = run_rows(on)
    assert (row.run_id, row.status, row.error) == (run["run_id"], "failed", PULL_MERGED)
    assert row.verdict is None and row.plan is None
    assert fake_model.chat_requests == []
    assert draft_rows(on) == []
    assert len(queued_steps(on)) == 1


def test_a_pull_request_that_changes_mid_run_fails_the_run_and_keeps_the_drafts(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    start(client)
    invented = on_app(12, "print is shadowed by an import.", "from builtins import print")
    fake_model.script.append(answer("app: the greeting is printed.", [NAMING, invented]))
    run_step(on, 0)
    pull.head_sha = "c" * 40

    run_step(on, 1)

    (row,) = run_rows(on)
    assert (row.status, row.error) == ("failed", jobs.HEAD_MOVED)
    assert row.summary == "src/app.py: app: the greeting is printed."
    # Counted for the files reviewed before the failure.
    assert row.unverified_count == 1
    assert row.finished_at is not None
    assert len(draft_rows(on)) == 1
    assert len(fake_model.chat_requests) == 1
    assert len(queued_steps(on)) == 2


def test_without_the_repository_each_file_is_reviewed_from_its_diff_and_the_summary_says_so(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI
) -> None:
    del fake.repo(SLUG).tarballs[HEAD]
    start(client)
    fake_model.script.extend(
        [answer("app: fine.", [NAMING]), answer("Fine overall.", [], duplicates=[])]
    )

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.comment_count) == ("done", 1)
    assert row.summary == f"Fine overall.\n\n{CONTEXT_MISSING}\n\n{NOT_REVIEWED}"
    first_user = fake_model.chat_requests[0]["messages"][1]["content"]
    assert "=== diff: src/app.py ===" in first_user
    assert "=== file after the change" not in first_user


def test_the_drafts_anchor_to_the_head_the_first_step_read(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    run = start(client)
    pull.head_sha = "c" * 40
    fake_model.script.extend([answer("ok", [NAMING]), answer("ok", [])])

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.run_id, row.status, row.commit_sha) == (run["run_id"], "done", "c" * 40)
    assert {d.commit_sha for d in draft_rows(on)} == {"c" * 40}


def test_with_no_file_the_model_can_read_the_run_is_done_in_one_step(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    fake.repo(SLUG).files[pull.number] = [
        FakeFile("logo.png", status="added", additions=0, deletions=0, patch=None)
    ]
    start(client)

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.units_total, row.units_done, row.comment_count) == ("done", 1, 1, 0)
    assert row.summary.startswith("Nothing was reviewed")
    assert fake_model.chat_requests == []
    assert len(queued_steps(on)) == 1


# --- the verdict --------------------------------------------------------------------------


def run_page(client: TestClient) -> dict[str, Any]:
    run: dict[str, Any] = client.get(f"/api/tasks/{TASK}/review").json()["runs"][0]
    return run


def test_the_verdict_is_stored_by_the_last_step_and_shown_once_the_run_is_done(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.script.extend([answer("app.", []), answer("Fine.", [], verdict="changes")])

    run_step(on, 0)

    # Open: no verdict yet, however the model's notes are stored.
    assert run_rows(on)[0].verdict is None
    assert run_page(client)["verdict"] is None

    run_step(on, 1)

    assert run_rows(on)[0].verdict == "changes"
    assert run_page(client)["verdict"] == "changes"


@pytest.mark.parametrize("extra", [{}, {"verdict": "approve"}], ids=["missing", "unknown"])
def test_a_missing_or_unknown_verdict_is_stored_as_unclear(
    client: TestClient, on: Settings, fake_model: FakeOpenAI, extra: dict[str, Any]
) -> None:
    start(client)
    fake_model.script.extend([answer("app.", []), answer("Fine.", [], **extra)])

    run_chain(on)

    assert run_rows(on)[0].verdict == "unclear"
    assert run_page(client)["verdict"] == "unclear"


def test_a_run_that_never_called_the_model_has_no_verdict(
    client: TestClient, fake: FakeGitHub, pull: FakePull, on: Settings
) -> None:
    fake.repo(SLUG).files[pull.number] = [
        FakeFile("logo.png", status="added", additions=0, deletions=0, patch=None)
    ]
    start(client)

    run_chain(on)

    assert run_rows(on)[0].status == "done"
    assert run_page(client)["verdict"] is None


def test_a_failed_run_has_no_verdict(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.down = True

    run_chain(on)

    assert run_page(client)["status"] == "failed"
    assert run_page(client)["verdict"] is None


def test_a_run_from_before_verdicts_shows_none(client: TestClient, on: Settings) -> None:
    run = start(client)
    fetch(
        on,
        "UPDATE review_runs SET status = 'done', summary = 'Old.', verdict = NULL, plan = NULL "
        "WHERE run_id = :id RETURNING 1",
        id=run["run_id"],
    )

    page = run_page(client)

    assert (page["summary"], page["verdict"], page["skipped"], page["current_path"]) == (
        "Old.",
        None,
        [],
        None,
    )


# --- the plan: skipped files and the file being read ------------------------------------------


def test_the_first_step_stores_the_plan_and_the_current_path_follows_the_steps(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    # The file the model cannot read sits between the two it reads: the step
    # number is no index into the changed files.
    add_util(fake, pull)
    start(client)
    assert (run_page(client)["current_path"], run_page(client)["skipped"]) == (None, [])
    fake_model.script.extend([answer("app.", []), answer("util.", []), answer("Fine.", [])])
    plan = {
        "planned": ["src/app.py", "src/util.py"],
        "skipped": [{"path": "logo.png", "reason": "no_diff"}],
    }

    run_step(on, 0)

    assert run_rows(on)[0].plan == plan
    page = run_page(client)
    assert (page["status"], page["units_done"], page["units_total"]) == ("running", 1, 3)
    assert page["current_path"] == "src/util.py"
    assert page["skipped"] == plan["skipped"]

    run_step(on, 1)

    page = run_page(client)
    # Both files are read: the next step is the one over the whole pull request.
    assert (page["units_done"], page["current_path"]) == (2, None)


def test_a_file_whose_answer_cannot_be_read_is_named_and_the_run_goes_on(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    start(client)
    fake_model.script.extend(
        [
            Reply(content="I could not review this file."),
            answer("util.", [on_util(2, "Why shout?", "return text.upper()")]),
            answer("Fine.", [], verdict="merge"),
        ]
    )

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.error, row.units_done, row.comment_count) == ("done", None, 3, 1)
    # Nobody read src/app.py: the model's "merge" does not stand.
    assert row.verdict == "unclear"
    assert "Not reviewed (the model's answer could not be read): src/app.py." in row.summary


def test_a_run_with_no_readable_answer_about_any_file_fails(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.script.append(Reply(content="I could not review this file."))

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.error) == ("failed", MALFORMED)
    # The consolidation was not asked about nothing.
    assert len(fake_model.chat_requests) == 1


def set_guidelines(settings: Settings, text: str) -> None:
    fetch(
        settings,
        "UPDATE projects SET review_guidelines = :text WHERE project_id = 'p1' RETURNING 1",
        text=text,
    )


def test_guidelines_edited_mid_run_do_not_change_which_files_the_steps_read(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    # A diff that fits the room only while the guidelines are short.
    long_guidelines = "Review with care. " * 1000
    tokens = TokenBudget.of(on)
    short_room = unit_room(tokens, GUIDELINES)
    long_room = unit_room(tokens, long_guidelines)
    assert long_room < short_room
    chars = (short_room + long_room) // 2 * budget.CHARS_PER_TOKEN
    big = FakeFile("src/big.py", status="added", patch="@@ -0,0 +1,1 @@\n+" + "x" * chars)
    fake.repo(SLUG).files[pull.number].append(big)
    set_guidelines(on, long_guidelines)
    start(client)
    fake_model.script.extend([answer("app.", []), answer("util.", []), answer("Fine.", [])])
    plan = {
        "planned": ["src/app.py", "src/util.py"],
        "skipped": [
            {"path": "logo.png", "reason": "no_diff"},
            {"path": "src/big.py", "reason": "too_large_for_model"},
        ],
    }

    run_step(on, 0)
    # Now big.py would fit: a plan derived again would read it as the 3rd file.
    set_guidelines(on, GUIDELINES)
    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.error, row.units_total, row.units_done) == ("done", None, 3, 3)
    assert row.plan == plan
    reads = [r["messages"][1]["content"] for r in fake_model.chat_requests]
    assert len(reads) == 3
    assert "=== diff: src/app.py ===" in reads[0]
    assert "=== diff: src/util.py ===" in reads[1]
    assert "src/big.py" not in reads[1]
    # The summary names what the plan skipped, as shown on the run.
    assert "logo.png, src/big.py" in row.summary
    assert run_page(client)["skipped"] == plan["skipped"]


def test_a_file_of_the_plan_that_no_longer_fits_fails_the_run_and_says_why(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    long_guidelines = "Review with care. " * 1000
    tokens = TokenBudget.of(on)
    # A diff that fits with the short guidelines and not with the long ones.
    chars = (unit_room(tokens, GUIDELINES) + unit_room(tokens, long_guidelines)) // 2
    big = FakeFile(
        "src/big.py",
        status="added",
        patch="@@ -0,0 +1,1 @@\n+" + "x" * chars * budget.CHARS_PER_TOKEN,
    )
    app, logo = fake.repo(SLUG).files[pull.number]
    fake.repo(SLUG).files[pull.number] = [app, big, logo]
    start(client)
    fake_model.script.append(answer("app.", []))
    run_step(on, 0)
    set_guidelines(on, long_guidelines)

    run_step(on, 1)

    (row,) = run_rows(on)
    assert (row.status, row.error) == ("failed", jobs.GUIDELINES_CHANGED)
    # Only step 0 called the model.
    assert len(fake_model.chat_requests) == 1


def test_a_run_queued_before_plans_were_stored_fails_at_its_second_step(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.script.append(answer("app.", []))
    run_step(on, 0)
    fetch(on, "UPDATE review_runs SET plan = NULL RETURNING 1")

    run_step(on, 1)

    (row,) = run_rows(on)
    assert (row.status, row.error) == ("failed", jobs.NO_PLAN)
    assert len(fake_model.chat_requests) == 1


def test_a_finished_run_has_no_current_path_but_keeps_what_it_skipped(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.script.extend([answer("app.", []), answer("Fine.", [])])

    run_chain(on)

    page = run_page(client)
    assert page["status"] == "done"
    assert (page["current_path"], page["skipped"]) == (
        None,
        [{"path": "logo.png", "reason": "no_diff"}],
    )


def test_a_failed_run_has_no_current_path_but_keeps_what_it_skipped(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.script.append(answer("app.", []))
    run_step(on, 0)
    assert run_page(client)["current_path"] is None  # the last step is the one that is next
    fake_model.down = True

    run_step(on, 1)

    page = run_page(client)
    assert page["status"] == "failed"
    assert (page["current_path"], page["skipped"]) == (
        None,
        [{"path": "logo.png", "reason": "no_diff"}],
    )


def test_the_plan_says_why_each_skipped_file_is_skipped(
    client: TestClient, on: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    key = "-----BEGIN " + "PRIVATE KEY-----"
    fake.repo(SLUG).files[pull.number] += [
        FakeFile("deploy/key.pem", status="added", patch=f"@@ -0,0 +2,2 @@\n+{key}\n+MIIEvQ"),
        FakeFile("data/huge.json", status="added", patch="@@ -0,0 +1,1 @@\n+" + "x" * 400_000),
    ]
    start(client)

    run_step(on, 0)

    assert run_page(client)["skipped"] == [
        {"path": "logo.png", "reason": "no_diff"},
        {"path": "deploy/key.pem", "reason": "secret"},
        {"path": "data/huge.json", "reason": "too_large_for_model"},
    ]


# --- failures -----------------------------------------------------------------------------


def test_a_failing_model_marks_the_run_failed(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    start(client)
    fake_model.down = True

    run_chain(on)

    (row,) = run_rows(on)
    assert row.status == "failed"
    assert row.error
    assert row.summary is None
    assert row.finished_at is not None
    assert fetch(on, "SELECT count(*) FROM review_comments")[0][0] == 0


def test_a_failing_github_marks_the_run_failed(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    start(client)
    fake.down = True

    run_chain(on)

    (row,) = run_rows(on)
    assert row.status == "failed"
    assert "GitHub" in row.error


def test_a_run_that_is_no_longer_queued_is_left_alone(
    client: TestClient, on: Settings, fake_model: FakeOpenAI
) -> None:
    run = start(client)
    fetch(
        on,
        "UPDATE review_runs SET status = 'failed', error = 'gave up' WHERE run_id = :id "
        "RETURNING 1",
        id=run["run_id"],
    )

    run_chain(on)

    (row,) = run_rows(on)
    assert (row.status, row.error) == ("failed", "gave up")
    assert fake_model.chat_requests == []


def test_a_step_of_a_run_given_up_meanwhile_does_nothing(
    client: TestClient, on: Settings, fake: FakeGitHub, fake_model: FakeOpenAI, pull: FakePull
) -> None:
    add_util(fake, pull)
    run = start(client)
    fake_model.script.append(answer("app: fine.", [NAMING]))
    run_step(on, 0)
    fetch(
        on,
        "UPDATE review_runs SET status = 'failed', error = 'gave up' WHERE run_id = :id "
        "RETURNING 1",
        id=run["run_id"],
    )

    run_step(on, 1)

    (row,) = run_rows(on)
    assert (row.status, row.error, row.units_done) == ("failed", "gave up", 1)
    assert len(fake_model.chat_requests) == 1
