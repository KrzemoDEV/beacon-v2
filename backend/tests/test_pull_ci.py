"""The CI state of a pull request: what is read, what it says and what it forbids."""

import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.domain.checks import Check, CheckState, CiReport, CiSource, CiState
from beacon.github import sync
from beacon.github.client import GitHubClient
from beacon.models import GitHubRepo, Pull
from tests.board_helpers import fetch, run_db
from tests.fakes.github_server import FakeGitHub, make_key_pair
from tests.review_helpers import (
    HEAD,
    PULL,
    REVIEW_URL,
    SLUG,
    add_task,
    github_on,
    open_pull,
    panel,
    work,
)


def run(
    name: str, conclusion: str | None, *, status: str = "completed", run_id: int | None = None
) -> dict[str, Any]:
    url = f"https://github.com/{SLUG}/actions/runs/1/job/{name}"
    run_id = zlib.crc32(name.encode()) if run_id is None else run_id
    return {
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "html_url": url,
    }


@pytest.fixture
def fake_and_settings(settings: Settings, tmp_path: Path) -> tuple[FakeGitHub, Settings]:
    keys = make_key_pair()
    on = github_on(settings, keys, tmp_path)
    fake = FakeGitHub(public_key=keys[1])
    open_pull(fake)
    add_task(on)
    return fake, on


@pytest.fixture
def fake(fake_and_settings: tuple[FakeGitHub, Settings]) -> FakeGitHub:
    return fake_and_settings[0]


@pytest.fixture
def client(fake_and_settings: tuple[FakeGitHub, Settings]) -> Iterator[TestClient]:
    with panel(fake_and_settings[1], fake_and_settings[0]) as client:
        yield client


def page(client: TestClient) -> dict[str, Any]:
    response = client.get(REVIEW_URL)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def listed(client: TestClient) -> dict[str, Any] | None:
    ci: dict[str, Any] | None = client.get("/api/pulls").json()["pulls"][0]["ci"]
    return ci


def test_failed_required_check_is_shown_and_blocks_the_merge(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [run("lint", "success"), run("tests", "failure")]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert body["ci"]["state"] == "failed"
    assert body["ci"]["blocking"] is True
    first = body["ci"]["checks"][0]
    assert (first["name"], first["state"], first["required"]) == ("tests", "failed", True)
    assert first["url"].endswith("/job/tests")
    assert body["merge"] == {"available": False, "reason": "required checks failed: 'tests'"}
    assert listed(client) == {
        "state": "failed",
        "blocking": True,
        "check": "tests",
        "url": first["url"],
    }
    merge = client.post(
        f"/api/pulls/{PULL}/review/merge", json={"head_sha": HEAD, "base_branch": "main"}
    )
    assert merge.status_code == 409
    assert "tests" in merge.json()["detail"]


@pytest.mark.parametrize("where", ["ruleset_checks", "protected_checks"])
def test_required_check_nobody_reported_has_not_finished(
    client: TestClient, fake: FakeGitHub, where: str
) -> None:
    getattr(fake.repo(SLUG), where)["main"] = ["build"]

    body = page(client)

    assert body["ci"]["state"] == "pending"
    assert body["merge"]["reason"] == "required checks not finished: 'build'"


def test_passed_required_checks_leave_the_merge_to_the_approval(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [run("tests", "success"), run("docs", "failure")]
    repo.statuses[HEAD] = [
        {"context": "deploy", "state": "success", "target_url": "https://x.test/"}
    ]
    repo.ruleset_checks["main"] = ["tests", "deploy"]
    client.get(REVIEW_URL)
    submitted = client.post(
        f"/api/pulls/{PULL}/review/submit",
        json={"head_sha": HEAD, "base_branch": "main", "event": "APPROVE"},
    )
    assert submitted.status_code == 200, submitted.text

    body = page(client)

    assert body["merge"] == {"available": True, "reason": None}
    # An optional failure is still shown, and a link elsewhere is not passed on.
    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("failed", False)
    deploy = next(c for c in body["ci"]["checks"] if c["name"] == "deploy")
    assert deploy["url"] == f"https://github.com/{SLUG}/pull/1/checks"


@pytest.mark.parametrize("denied", [{"check-runs"}, {"status"}, {"check-runs", "status"}])
def test_without_permission_the_state_is_unknown(
    client: TestClient, fake: FakeGitHub, denied: set[str]
) -> None:
    fake.denied = denied
    fake.repo(SLUG).ruleset_checks["main"] = ["build"]

    body = page(client)

    assert body["ci"]["state"] == "unknown"
    assert body["ci"]["blocking"] is False
    summary = listed(client)
    assert summary is not None and summary["state"] == "unknown"


def test_unreadable_rules_leave_required_unknown(client: TestClient, fake: FakeGitHub) -> None:
    fake.denied = {"rules"}
    fake.repo(SLUG).check_runs[HEAD] = [run("tests", "failure")]

    body = page(client)

    assert body["ci"]["unread"] == ["required_checks"]
    assert body["ci"]["checks"][0]["required"] is None
    assert body["ci"]["blocking"] is False


def test_merge_refused_by_github_shows_its_message(client: TestClient, fake: FakeGitHub) -> None:
    client.get(REVIEW_URL)
    client.post(
        f"/api/pulls/{PULL}/review/submit",
        json={"head_sha": HEAD, "base_branch": "main", "event": "APPROVE"},
    )
    # The reads of the merge go through; only the merge itself is refused.
    refused = {"message": 'Required status check "tests"\n is failing.'}
    fake.merge_refusal = (405, refused)

    response = client.post(
        f"/api/pulls/{PULL}/review/merge", json={"head_sha": HEAD, "base_branch": "main"}
    )

    assert response.status_code == 502
    assert response.json()["detail"] == (
        'GitHub refused the request (HTTP 405): Required status check "tests" is failing.'
    )


def test_list_drops_the_state_of_another_commit(
    client: TestClient, fake_and_settings: tuple[FakeGitHub, Settings]
) -> None:
    fake, settings = fake_and_settings
    fake.repo(SLUG).check_runs[HEAD] = [run("tests", "success")]
    page(client)
    assert listed(client) is not None

    async def push(db: AsyncSession) -> None:
        await db.execute(update(Pull).values(head_sha="b" * 40))

    run_db(settings, push)

    assert listed(client) is None


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([], CiState.NONE),
        ([CheckState.PASSED, CheckState.SKIPPED], CiState.PASSED),
        ([CheckState.PASSED, CheckState.QUEUED], CiState.PENDING),
        ([CheckState.RUNNING, CheckState.FAILED], CiState.FAILED),
    ],
)
def test_state_of_a_report(states: list[CheckState], expected: CiState) -> None:
    checks = tuple(Check(f"c{i}", state, False, "u") for i, state in enumerate(states))

    assert CiReport(checks).state is expected
    assert CiReport(checks, frozenset({CiSource.CHECK_RUNS})).state is not CiState.PASSED


def test_sync_stores_the_state_for_the_list(
    client: TestClient,
    fake_and_settings: tuple[FakeGitHub, Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake, settings = fake_and_settings
    fake.repo(SLUG).check_runs[HEAD] = [run("tests", None, status="in_progress")]

    monkeypatch.setattr(sync, "shared", lambda s: GitHubClient(s, transport=fake.transport()))

    work(settings, sync.SYNC_JOB)

    summary = listed(client)
    assert summary is not None
    assert (summary["state"], summary["check"]) == ("pending", "tests")


def test_a_superseded_run_of_a_check_does_not_count(client: TestClient, fake: FakeGitHub) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [run("tests", "success", run_id=2), run("tests", "cancelled", run_id=1)]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("passed", False)
    assert len(body["ci"]["checks"]) == 1


def test_statuses_cut_at_the_limit_are_unknown(client: TestClient, fake: FakeGitHub) -> None:
    fake.repo(SLUG).statuses[HEAD] = [
        {"context": f"s{i}", "state": "success", "target_url": None} for i in range(301)
    ]
    fake.repo(SLUG).ruleset_checks["main"] = ["s300"]

    body = page(client)

    assert body["ci"]["state"] == "unknown"
    assert body["ci"]["blocking"] is False


def workflow_run(
    suite: int,
    *,
    workflow: int = 1,
    event: str = "pull_request",
    status: str = "completed",
    pulls: tuple[int, ...] = (1,),
    started: int | None = None,
) -> dict[str, Any]:
    """An Actions run whose check suite is ``suite``; a later one has a higher id."""
    return {
        "id": suite,
        "check_suite_id": suite,
        "workflow_id": workflow,
        "event": event,
        "status": status,
        # The minute its latest attempt began; by default the order of creation.
        "run_started_at": f"2026-01-01T00:{suite if started is None else started:02}:00Z",
        "head_branch": "work",
        "pull_requests": [{"number": n} for n in pulls],
    }


def in_suite(suite: int, check: dict[str, Any]) -> dict[str, Any]:
    return check | {"check_suite": {"id": suite}}


def use_fake(monkeypatch: pytest.MonkeyPatch, fake: FakeGitHub) -> None:
    monkeypatch.setattr(sync, "shared", lambda s: GitHubClient(s, transport=fake.transport()))


def asked(fake: FakeGitHub, suffix: str) -> int:
    return sum(r.path.endswith(suffix) for r in fake.api_requests())


def test_sync_stops_asking_for_what_it_may_not_read(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    fake.add_pull(SLUG, head="other", head_sha="b" * 40)
    fake.denied = {"check-runs", "status"}
    use_fake(monkeypatch, fake)

    work(settings, sync.SYNC_JOB)

    assert (asked(fake, "/check-runs"), asked(fake, "/status")) == (1, 1)


def test_sync_leaves_the_checks_when_github_does_not_answer(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    fake.add_pull(SLUG, head="other", head_sha="b" * 40)
    fake.unanswered = {"check-runs"}
    use_fake(monkeypatch, fake)

    work(settings, sync.SYNC_JOB)

    assert asked(fake, "/check-runs") == 1
    # The pull requests were read: the repository is not reported as unreadable.
    errors = fetch(settings, "SELECT error FROM github_repos")
    assert [row.error for row in errors] == [None]


def test_an_outage_of_the_checks_leaves_every_repository_synced(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    for i in range(3):
        fake.add_pull(f"acme/r{i}", head="work", head_sha="b" * 40)
    fake.unanswered = {"check-runs"}
    use_fake(monkeypatch, fake)

    work(settings, sync.SYNC_JOB)

    assert asked(fake, "/pulls") == 4
    assert asked(fake, "/check-runs") == 2


def test_a_failed_job_is_not_hidden_by_a_newer_one_of_its_name(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [run("test", "failure", run_id=1), run("test", "success", run_id=2)]
    repo.ruleset_checks["main"] = ["test"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("failed", True)


@pytest.mark.parametrize(("conclusion", "shown"), [(None, False), ("success", True)])
def test_a_merged_pull_is_not_listed_as_running_forever(
    client: TestClient,
    fake_and_settings: tuple[FakeGitHub, Settings],
    conclusion: str | None,
    shown: bool,
) -> None:
    fake, settings = fake_and_settings
    status = "completed" if conclusion else "in_progress"
    fake.repo(SLUG).check_runs[HEAD] = [run("tests", conclusion, status=status)]
    page(client)

    async def merged(db: AsyncSession) -> None:
        await db.execute(update(Pull).values(state="merged"))

    run_db(settings, merged)

    assert (listed(client) is not None) is shown


@pytest.mark.parametrize(
    ("workflows", "denied", "expected"),
    [
        # The same workflow triggered again: its newer run replaces the failed one.
        ([(1, "pull_request"), (1, "pull_request")], False, "passed"),
        # Two workflows, or two events, with a job of one name: both count.
        ([(1, "pull_request"), (2, "pull_request")], False, "failed"),
        ([(1, "push"), (1, "pull_request")], False, "failed"),
        # Without "Actions: read" a failure is never dropped.
        ([(1, "pull_request"), (1, "pull_request")], True, "failed"),
    ],
)
def test_a_repeated_check_name_is_told_apart_by_its_workflow(
    client: TestClient,
    fake: FakeGitHub,
    workflows: list[tuple[int, str]],
    denied: bool,
    expected: str,
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [
        run("title", "failure", run_id=1) | {"check_suite": {"id": 11}},
        run("title", "success", run_id=2) | {"check_suite": {"id": 12}},
    ]
    repo.workflow_runs[HEAD] = [
        workflow_run(suite, workflow=workflow, event=event)
        for suite, (workflow, event) in zip((11, 12), workflows, strict=True)
    ]
    repo.ruleset_checks["main"] = ["title"]
    fake.denied = {"actions"} if denied else set()

    body = page(client)

    assert body["ci"]["state"] == expected
    assert body["ci"]["blocking"] is (expected == "failed")


def test_an_open_pull_out_of_reach_shows_no_ci_state(
    client: TestClient,
    fake_and_settings: tuple[FakeGitHub, Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake, settings = fake_and_settings
    fake.repo(SLUG).check_runs[HEAD] = [run("tests", None, status="in_progress")]
    use_fake(monkeypatch, fake)
    work(settings, sync.SYNC_JOB)
    assert listed(client) is not None

    async def removed(db: AsyncSession) -> None:
        await db.execute(update(GitHubRepo).values(installed=False))

    run_db(settings, removed)

    assert listed(client) is None


def test_sync_asks_once_for_actions_runs_it_may_not_read(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    fake.add_pull(SLUG, head="other", head_sha="b" * 40)
    for sha in (HEAD, "b" * 40):
        fake.repo(SLUG).check_runs[sha] = [
            run("title", "success", run_id=n) | {"check_suite": {"id": n}} for n in (1, 2)
        ]
    fake.denied = {"actions"}
    use_fake(monkeypatch, fake)

    work(settings, sync.SYNC_JOB)

    assert (asked(fake, "/check-runs"), asked(fake, "/actions/runs")) == (2, 1)


def test_a_run_cancelled_by_another_event_does_not_count(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [
        run("tests", "cancelled", run_id=1) | {"check_suite": {"id": 11}},
        run("tests", "success", run_id=2) | {"check_suite": {"id": 12}},
    ]
    repo.workflow_runs[HEAD] = [workflow_run(11, event="push"), workflow_run(12)]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("passed", False)


def test_sync_lists_every_repository_when_there_is_no_time_for_checks(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    fake.add_pull("acme/other", head="work", head_sha="b" * 40)
    use_fake(monkeypatch, fake)
    monkeypatch.setattr(sync, "CI_DEADLINE_SECONDS", 0)

    work(settings, sync.SYNC_JOB)

    rows = fetch(settings, "SELECT ci FROM pull_requests")
    assert [row.ci for row in rows] == [None, None]
    assert [row.error for row in fetch(settings, "SELECT error FROM github_repos")] == [None, None]


def test_sync_asks_once_per_repository_for_required_checks_it_may_not_read(
    fake_and_settings: tuple[FakeGitHub, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, settings = fake_and_settings
    fake.add_pull(SLUG, head="other", base="release", head_sha="b" * 40)
    fake.denied = {"rules"}
    use_fake(monkeypatch, fake)

    work(settings, sync.SYNC_JOB)

    asked_rules = [r.path for r in fake.api_requests() if "/rules/branches/" in r.path]
    assert len(asked_rules) == 1


def test_a_run_for_another_pull_request_does_not_hide_a_failure(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [
        in_suite(11, run("tests", "failure", run_id=1)),
        in_suite(12, run("tests", "success", run_id=2)),
    ]
    # One head, two pull requests: GitHub ties each run to both.
    repo.workflow_runs[HEAD] = [workflow_run(n, pulls=(1, 2)) for n in (11, 12)]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("failed", True)


@pytest.mark.parametrize("old", ["success", "failure"])
def test_a_job_the_new_run_has_not_reported_yet_is_not_finished(
    client: TestClient, fake: FakeGitHub, old: str
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [
        in_suite(11, run("build", "success", run_id=1)),
        in_suite(11, run("tests", old, run_id=2)),
        in_suite(12, run("build", None, status="in_progress", run_id=3)),
    ]
    repo.workflow_runs[HEAD] = [workflow_run(11), workflow_run(12, status="in_progress")]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert body["ci"]["state"] == "pending"
    assert body["merge"]["reason"] == "required checks not finished: 'tests'"


def test_a_new_run_that_ended_without_a_job_replaces_nothing(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [in_suite(11, run("tests", "success", run_id=1))]
    repo.workflow_runs[HEAD] = [workflow_run(11), workflow_run(12)]
    repo.ruleset_checks["main"] = ["tests"]

    assert page(client)["ci"]["state"] == "passed"


@pytest.mark.parametrize("cancelled", [True, False])
def test_a_rerun_of_the_older_run_is_the_one_that_counts(
    client: TestClient, fake: FakeGitHub, cancelled: bool
) -> None:
    repo = fake.repo(SLUG)
    # Run 11 was run again: the same suite, a check run newer than suite 12's.
    repo.check_runs[HEAD] = [
        in_suite(12, run("tests", "cancelled" if cancelled else "failure", run_id=2)),
        in_suite(11, run("tests", "success", run_id=3)),
    ]
    repo.workflow_runs[HEAD] = [workflow_run(11, started=13), workflow_run(12)]
    repo.ruleset_checks["main"] = ["tests"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("passed", False)


def test_viewing_a_merged_pull_request_keeps_the_ci_state_it_had(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [run("tests", "success")]
    page(client)
    # What GitHub lists after the merge would be judged differently.
    repo.check_runs[HEAD] = [run("tests", "failure")]
    repo.pulls[0].merged = True

    body = page(client)

    assert body["ci"] is None
    after = client.get("/api/pulls").json()["pulls"][0]
    assert (after["state"], after["ci"]["state"]) == ("merged", "passed")


def test_a_job_an_older_run_starts_late_does_not_replace_the_newer_run(
    client: TestClient, fake: FakeGitHub
) -> None:
    repo = fake.repo(SLUG)
    repo.check_runs[HEAD] = [
        in_suite(12, run("build", "failure", run_id=3)),
        in_suite(11, run("build", "success", run_id=2)),
        # Run 11's dependent job, created after everything run 12 reported.
        in_suite(11, run("tests", "success", run_id=6)),
    ]
    repo.workflow_runs[HEAD] = [workflow_run(11), workflow_run(12)]
    repo.ruleset_checks["main"] = ["build"]

    body = page(client)

    assert (body["ci"]["state"], body["ci"]["blocking"]) == ("failed", True)
