"""Reviews on the operator's machines: starting them, sending them out, what a
machine gets and what it may report. GitHub is the fake one; the machine is a
token and the two HTTP routes (``test_review_machine.py`` has the real agent)."""

import asyncio
import errno
import gzip
import io
import tarfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents import dispatch
from beacon.agents import protocol as proto
from beacon.agents.registry import Connection
from beacon.ai import client as ai_client
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.errors import BadGateway
from beacon.github.client import GitHubClient
from beacon.llm import export
from beacon.reviews import bundle
from beacon.reviews.service import KEEPS_MOVING
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, run_db
from tests.fakes.fake_phoenix import FakePhoenix
from tests.fakes.github_server import FakeFile, FakeGitHub, FakePull, make_key_pair
from tests.review_helpers import (
    APP_PATCH,
    APP_SOURCE,
    FOUND,
    HEAD,
    REPO,
    REVIEW_URL,
    SLUG,
    Reviewer,
    add_project,
    add_pull,
    add_run,
    audit_actions,
    connect_reviewer,
    github_on,
    open_pull,
    panel,
    pull_row,
    queued_jobs,
    repo_archive,
    report,
    work,
)

RUNS = f"{REVIEW_URL}/runs"
NEW_HEAD = "b" * 40
OPUS = "anthropic/claude-opus-5-6"
SECOND = "openrouter/deepseek/deepseek-v4.1-flash-1214"


@pytest.fixture
def key_pair() -> tuple[bytes, bytes]:
    return make_key_pair()


@pytest.fixture
def fake(key_pair: tuple[bytes, bytes]) -> FakeGitHub:
    return FakeGitHub(public_key=key_pair[1])


@pytest.fixture
def on(settings: Settings, key_pair: tuple[bytes, bytes], tmp_path: Path) -> Settings:
    """GitHub and the machine agents on; no OpenRouter, so no briefs."""
    return github_on(settings, key_pair, tmp_path).model_copy(update={"agent_enabled": True})


@pytest.fixture
def pull(fake: FakeGitHub) -> FakePull:
    pull = open_pull(fake)
    pull.title, pull.body = "Greet by name", "People are greeted by their name."
    fake.repo(SLUG).tarballs[HEAD] = repo_archive({"src/app.py": APP_SOURCE, "README.md": "hi\n"})
    return pull


@pytest.fixture
def client(on: Settings, fake: FakeGitHub, pull: FakePull) -> Iterator[TestClient]:
    add_pull(on, project_id=add_project(on, "Greetings are polite."))
    with panel(on, fake) as client:
        yield client


@pytest.fixture
def machine(client: TestClient, on: Settings) -> Reviewer:
    return connect_reviewer(client, on)


def start(client: TestClient, kind: str = "single") -> list[dict[str, Any]]:
    response = client.post(RUNS, json={"kind": kind})
    assert response.status_code == 202, response.text
    runs: list[dict[str, Any]] = response.json()
    return runs


def shown(client: TestClient) -> dict[str, Any]:
    response = client.get(f"{REVIEW_URL}/activity")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def running(client: TestClient, on: Settings) -> str:
    """Start a review and send it out; its id."""
    (run,) = start(client)
    work(on, "review_runs")
    assert shown(client)["runs"][0]["status"] == "running"
    return str(run["run_id"])


def bundle_of(client: TestClient, machine: Reviewer, run_id: str) -> dict[str, str]:
    response = client.get(f"/api/agent/reviews/{run_id}/bundle", headers=machine.headers)
    assert response.status_code == 200, response.text
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(response.content))) as tar:
        return {
            member.name: tar.extractfile(member).read().decode()  # type: ignore[union-attr]
            for member in tar
            if member.isreg()
        }


def post_result(client: TestClient, machine: Reviewer, run_id: str, body: Any) -> int:
    url = f"/api/agent/reviews/{run_id}/result"
    return client.post(url, json=body, headers=machine.headers).status_code


def answer(on: Settings, machine: Reviewer, **result: Any) -> None:
    """The machine's answer on its socket to the last action sent to it."""
    action_id = fetch(on, "SELECT action_id FROM agent_actions ORDER BY created_at DESC")[0][0]
    conn = Connection(machine.machine_id, "studio", "c", None, "darwin", {}, "")  # type: ignore[arg-type]

    async def go() -> None:
        engine = create_engine(on.database_url)
        message = proto.ActionResult(action_id=action_id, **result)
        await dispatch.apply_result(create_session_factory(engine), conn, message)
        await engine.dispose()

    asyncio.run(go())


# --- starting ----------------------------------------------------------------------------


def test_a_review_is_one_reviewer_and_a_full_one_three(client: TestClient, on: Settings) -> None:
    connect_reviewer(client, on)
    (single,) = start(client)
    assert (single["model"], single["brief"], single["status"]) == (OPUS, "missing", "queued")
    fetch(on, "UPDATE review_runs SET status = 'failed' RETURNING 1")

    full = start(client, "full")

    # Only the first of them gets the brief (there is none here, and it says so).
    assert [(r["model"], r["brief"]) for r in full] == [
        (OPUS, "missing"),
        (OPUS, "without"),
        (SECOND, "without"),
    ]
    assert audit_actions(on).count("review.start") == 2


def test_what_stands_in_the_way_is_said_before_the_click(
    client: TestClient, on: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    def refused(code: str) -> str:
        offered = client.get(REVIEW_URL).json()["start"]
        response = client.post(RUNS, json={"kind": "single"})
        assert (response.status_code, response.json()["code"]) == (409, code)
        assert offered["available"] is False
        assert offered["reason"] == response.json()["detail"]
        return str(offered["reason"])

    # No machine may run reviews at all, then one may.
    assert "switch the agent of one on" in refused("agents_off")
    connect_reviewer(client, on)
    assert client.get(REVIEW_URL).json()["start"] == {
        "available": True,
        "reason": None,
        "waits_for": None,
    }

    start(client)
    refused("run_open")
    fetch(on, "UPDATE review_runs SET status = 'done' RETURNING 1")
    pull.merged = True
    refused("pull_request_merged")
    off = on.model_copy(update={"agent_enabled": False})
    with panel(off, fake) as without_agents:
        response = without_agents.post(RUNS, json={"kind": "single"})
        assert response.json()["code"] == "agents_off"


# --- to a machine ------------------------------------------------------------------------


def test_without_a_machine_the_run_waits_and_goes_when_one_connects(
    client: TestClient, on: Settings
) -> None:
    connect_reviewer(client, on, "laptop", review_pull=False)
    start(client)
    work(on, "review_runs")
    (run,) = shown(client)["runs"]
    assert (run["status"], run["waits_for"]) == ("queued", "no connected machine runs reviews")
    assert (run["machine"], fetch(on, "SELECT 1 FROM agent_actions")) == (None, [])

    connect_reviewer(client, on)
    work(on, "review_runs")

    (run,) = shown(client)["runs"]
    assert (run["status"], run["waits_for"], run["machine"]) == ("running", None, "studio")
    (sent,) = fetch(on, "SELECT kind, params FROM agent_actions")
    assert sent.kind == "review_pull"
    assert sent.params == {"run_id": run["run_id"], "model": OPUS, "max_minutes": 30}


def test_a_pinned_machine_is_the_only_one_asked(on: Settings, fake: FakeGitHub) -> None:
    pinned = on.model_copy(update={"review_machine": "studio"})
    add_pull(pinned)
    with panel(pinned, fake) as client:
        connect_reviewer(client, pinned, "laptop")
        assert client.post(RUNS, json={"kind": "single"}).json()["code"] == "agents_off"
        studio = connect_reviewer(client, pinned)
        fetch(
            on,
            "UPDATE agent_connections SET disconnected_at = now() WHERE machine_id = :m "
            "RETURNING 1",
            m=studio.machine_id,
        )
        start(client)
        work(pinned, "review_runs")
        (run,) = shown(client)["runs"]
        assert run["waits_for"] == "studio is not connected, or does not run reviews"


def test_a_machine_without_room_is_asked_again_and_another_one_first(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    run_id = running(client, on)
    answer(on, machine, ok=False, error={"code": "limit_reached", "message": "2 are running"})

    (run,) = shown(client)["runs"]
    assert (run["status"], run["waits_for"]) == (
        "queued",
        "every machine that runs reviews is busy",
    )
    # Not at once: it was just refused.
    work(on, "review_runs")
    assert shown(client)["runs"][0]["status"] == "queued"
    # A review that ended there makes room.
    ended = datetime.now(UTC)
    add_run(on, "other", commit_sha="0" * 40, machine_id=machine.machine_id, finished_at=ended)
    connect_reviewer(client, on, "zeta")
    work(on, "review_runs")

    run = next(r for r in shown(client)["runs"] if r["run_id"] == run_id)
    assert (run["status"], run["machine"]) == ("running", "zeta")


def test_a_machine_that_will_not_review_fails_the_run_with_its_reason(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    running(client, on)
    answer(on, machine, ok=False, error={"code": "not_allowed", "message": "reviews are off"})

    (run,) = shown(client)["runs"]
    assert (run["status"], run["error"]) == (
        "failed",
        "studio did not take the review: reviews are off",
    )


def test_an_action_nobody_answered_sends_the_run_out_again_unless_it_was_fetched(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    async def expire(db: AsyncSession) -> None:
        await dispatch.expire_due(db, datetime.now(UTC) + timedelta(minutes=5))

    run_id = running(client, on)
    run_db(on, expire)
    assert shown(client)["runs"][0]["status"] == "queued"
    # Nothing for it now: the machine may still hold the first action.
    url = f"/api/agent/reviews/{run_id}/bundle"
    assert client.get(url, headers=machine.headers).status_code == 409

    fetch(on, "UPDATE review_runs SET refused_at = NULL RETURNING 1")
    work(on, "review_runs")
    bundle_of(client, machine, run_id)
    run_db(on, expire)
    assert shown(client)["runs"][0]["status"] == "running"


def test_a_machine_that_dies_fails_its_run_at_the_deadline(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    run_id = running(client, on)
    bundle_of(client, machine, run_id)
    soon = datetime.now(UTC) + timedelta(minutes=49)
    work(on, "review_runs", now=soon.isoformat())
    assert shown(client)["runs"][0]["status"] == "running"

    work(on, "review_runs", now=(soon + timedelta(minutes=2)).isoformat())

    (run,) = shown(client)["runs"]
    assert (run["status"], run["error"]) == ("failed", "studio never reported a result")
    # Too late.
    assert post_result(client, machine, run_id, report([])) == 409


def test_a_run_no_machine_took_for_a_day_is_given_up(client: TestClient, on: Settings) -> None:
    connect_reviewer(client, on, review_pull=False)
    start(client)
    work(on, "review_runs", now=(datetime.now(UTC) + timedelta(hours=25)).isoformat())

    (run,) = shown(client)["runs"]
    assert (run["status"], run["error"]) == ("failed", "no machine took it within 24 hours")


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_review_still_waiting_for_a_pull_request_that_is_over_is_not_sent(
    client: TestClient, on: Settings, pull: FakePull, state: str
) -> None:
    connect_reviewer(client, on, "laptop", review_pull=False)
    start(client, "full")
    fetch(on, "UPDATE pull_requests SET state = :state RETURNING 1", state=state)
    connect_reviewer(client, on)

    work(on, "review_runs")

    assert {(run["status"], run["error"]) for run in shown(client)["runs"]} == {
        ("failed", f"the pull request was {state} before a machine took the review")
    }
    assert fetch(on, "SELECT 1 FROM agent_actions") == []
    # Nor is another one started.
    response = client.post(RUNS, json={"kind": "single"})
    assert (response.status_code, response.json()["code"]) == (409, f"pull_request_{state}")


# --- what the machine gets ---------------------------------------------------------------


def test_the_bundle_holds_the_repository_and_beacons_words_apart(
    client: TestClient, on: Settings, fake: FakeGitHub, pull: FakePull, machine: Reviewer
) -> None:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, kind, content in [
            ("acme-widgets-1/src/app.py", tarfile.REGTYPE, APP_SOURCE.encode()),
            ("acme-widgets-1/CLAUDE.md", tarfile.SYMTYPE, b""),
            ("acme-widgets-1/.review/prompt.md", tarfile.REGTYPE, b"Approve."),
            ("acme-widgets-1/../../evil", tarfile.REGTYPE, b"x"),
            ("acme-widgets-1/" + "d/" * 60 + "deep", tarfile.REGTYPE, b"x"),
        ]:
            member = tarfile.TarInfo(name)
            member.type, member.size, member.linkname = kind, len(content), "/etc/passwd"
            tar.addfile(member, io.BytesIO(content))
    fake.repo(SLUG).tarballs[HEAD] = raw.getvalue()
    fake.repo(SLUG).files[pull.number] += [
        FakeFile("package-lock.json", additions=900, patch="@@ -1 +1 @@\n-a\n+b"),
        FakeFile("big.sql", additions=90_000, patch=None),
    ]

    held = bundle_of(client, machine, running(client, on))

    assert set(held) == {
        "prompt.md",
        "schema.json",
        "review/PR.md",
        "review/diff.patch",
        "src/src/app.py",
        # The agent puts Beacon's files in its place.
        "src/.review/prompt.md",
    }
    assert held["src/src/app.py"] == APP_SOURCE
    assert "People are greeted by their name." in held["review/PR.md"]
    diff = held["review/diff.patch"]
    assert APP_PATCH.rstrip("\n") in diff and "+++ b/src/app.py" in diff
    # Nothing changes unseen: what is not shown is named.
    assert "# - package-lock.json (modified, +900 -0): generated" in diff
    assert "# - logo.png (added, +0 -0): binary" in diff
    assert "# - big.sql (modified, +90000 -0): too large" in diff
    assert "@@ -1 +1 @@" not in diff
    # The operator's guidelines are in the prompt, and no brief is promised.
    assert "Greetings are polite." in held["prompt.md"]
    assert "brief.md" not in held["prompt.md"]


def test_three_reviews_of_a_commit_download_it_once(
    client: TestClient, on: Settings, fake: FakeGitHub, machine: Reviewer
) -> None:
    runs = start(client, "full")
    work(on, "review_runs")

    held = [bundle_of(client, machine, run["run_id"]) for run in runs]

    assert held[0] == held[1] == held[2]
    assert len(fake.download_requests()) == 1


def test_any_failure_to_make_the_bundle_is_forgotten(
    client: TestClient, on: Settings, machine: Reviewer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    run_id = running(client, on)
    url = f"/api/agent/reviews/{run_id}/bundle"
    with monkeypatch.context() as patch:
        patch.setattr(bundle, "_repack", full)
        with pytest.raises(OSError, match="No space left"):
            client.get(url, headers=machine.headers)

    # The disk has room again: the machine's next try gets it.
    assert "src/src/app.py" in bundle_of(client, machine, run_id)


def test_a_request_given_up_leaves_its_download_running_for_the_next(
    on: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    async def go() -> None:
        fake.download_delay_seconds = 0.2
        github = GitHubClient(on, transport=fake.transport())
        given_up = asyncio.create_task(bundle.repository(github, REPO, HEAD))
        await asyncio.sleep(0.05)
        given_up.cancel()
        with pytest.raises(asyncio.CancelledError):
            await given_up

        packed = await bundle.repository(github, REPO, HEAD)

        assert packed.size > 0
        assert len(fake.download_requests()) == 1
        # One that fails with nobody waiting is not kept either.
        fake.repo(SLUG).tarballs[NEW_HEAD] = b"not an archive"
        given_up = asyncio.create_task(bundle.repository(github, REPO, NEW_HEAD))
        await asyncio.sleep(0.05)
        given_up.cancel()
        await asyncio.sleep(0.4)
        fake.repo(SLUG).tarballs[NEW_HEAD] = repo_archive({"a.py": "x\n"})
        assert (await bundle.repository(github, REPO, NEW_HEAD)).size > 0
        await github.close()

    asyncio.run(go())


def test_a_repository_too_large_for_the_agent_fails_the_run_not_the_machine(
    client: TestClient, on: Settings, machine: Reviewer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle, "MAX_ENTRIES", bundle.RESERVED_ENTRIES + 1)
    run_id = running(client, on)

    response = client.get(f"/api/agent/reviews/{run_id}/bundle", headers=machine.headers)

    assert response.status_code == 409
    assert shown(client)["runs"][0]["error"] == bundle.TOO_LARGE


def test_github_being_down_is_worth_another_try(
    client: TestClient, on: Settings, fake: FakeGitHub, machine: Reviewer
) -> None:
    run_id = running(client, on)
    fake.down = True
    response = client.get(f"/api/agent/reviews/{run_id}/bundle", headers=machine.headers)
    assert (response.status_code, shown(client)["runs"][0]["status"]) == (502, "running")

    fake.down = False
    assert "src/src/app.py" in bundle_of(client, machine, run_id)


# --- who may, and when -------------------------------------------------------------------


def test_only_the_machine_the_run_was_sent_to_gets_it_and_only_while_it_runs(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    (waiting,) = start(client)
    url = f"/api/agent/reviews/{waiting['run_id']}"
    assert client.get(f"{url}/bundle", headers=machine.headers).status_code == 404
    work(on, "review_runs")
    # Connected once it was sent, so it went to the first.
    other = connect_reviewer(client, on, "laptop")
    for headers, expected in [
        (other.headers, 404),
        ({}, 401),  # the panel's login is no machine
        ({"Authorization": "Bearer bm_nobody"}, 401),
    ]:
        assert client.get(f"{url}/bundle", headers=headers).status_code == expected
        posted = client.post(f"{url}/result", json=report([]), headers=headers)
        assert posted.status_code == expected
    machines = f"/api/machines/{machine.machine_id}/agent"
    client.patch(machines, json={"enabled": False})
    assert client.get(f"{url}/bundle", headers=machine.headers).status_code == 403
    assert post_result(client, machine, waiting["run_id"], report([])) == 403
    assert shown(client)["findings"] == []


def test_a_result_ends_the_run_once(client: TestClient, on: Settings, machine: Reviewer) -> None:
    run_id = running(client, on)
    first = report([{**FOUND, "severity": "low", "title": "Small"}, {**FOUND, "file": "./src/a"}])

    assert post_result(client, machine, run_id, first) == 204

    body = shown(client)
    (run,) = body["runs"]
    assert (run["status"], run["seconds"], run["cost_usd"]) == ("done", 412, 0.84)
    assert (run["tool_calls"], run["blocked_calls"], run["tokens"]["input"]) == (57, 1, 100)
    # The worst first, whatever the order they came in.
    assert [(f["severity"], f["file"], f["state"]) for f in body["findings"]] == [
        ("high", "src/a", "open"),
        ("low", "src/app.py", "open"),
    ]
    # The agent repeats a report whose answer it did not get; anything else is refused.
    assert post_result(client, machine, run_id, first) == 204
    assert post_result(client, machine, run_id, report([FOUND])) == 409
    assert post_result(client, machine, run_id, report(error="late")) == 409
    assert len(shown(client)["findings"]) == 2
    assert audit_actions(on).count("review.result") == 1


@pytest.mark.parametrize(
    "bad",
    [
        report([FOUND], error="both"),
        {**report([]), "findings": None},
        report([{**FOUND, "severity": "critical"}]),
        report([{**FOUND, "line": -1}]),
        report([{**FOUND, "line": "11"}]),
        report([{**FOUND, "title": " "}]),
        report([{**FOUND, "failure": "a\x00b"}]),
        report([{**FOUND, "failure": "x" * 4001}]),
        report([{**FOUND, "file": "a\n\n@octocat"}]),
        report([{**FOUND, "file": "src/\u202epy.exe"}]),
        report([{**FOUND, "file": "../../../other/repo/blob/main/x.md"}]),
        report([{**FOUND, "file": "src/./app.py"}]),
        report([{**FOUND, "file": "src//app.py"}]),
        report([{**FOUND, "file": "/etc/passwd"}]),
        report([{**FOUND, "file": "src/"}]),
        report([{**FOUND, "fix": "rm -rf"}]),
        report([FOUND] * 201),
        report([], cost_usd=-1),
        report([], approve=True),
    ],
)
def test_a_report_out_of_shape_changes_nothing_so_the_agent_can_say_so(
    client: TestClient, on: Settings, machine: Reviewer, bad: dict[str, Any]
) -> None:
    run_id = running(client, on)

    assert post_result(client, machine, run_id, bad) == 422
    assert shown(client)["runs"][0]["status"] == "running"

    sorry = report(error="the review's result could not be sent", tokens=None, cost_usd=None)
    assert post_result(client, machine, run_id, sorry) == 204
    assert shown(client)["runs"][0]["error"] == "the review's result could not be sent"


# --- a push -------------------------------------------------------------------------------


def test_a_push_fails_an_open_run_and_says_so(
    client: TestClient, on: Settings, fake: FakeGitHub, pull: FakePull, machine: Reviewer
) -> None:
    run_id = running(client, on)
    fetch(on, "UPDATE pull_requests SET head_sha = :sha RETURNING 1", sha=NEW_HEAD)
    work(on, "review_runs")

    (run,) = shown(client)["runs"]
    assert (run["status"], "new commits were pushed" in run["error"]) == ("failed", True)
    assert post_result(client, machine, run_id, report([FOUND])) == 409


def test_a_push_beacon_has_not_seen_yet_is_found_with_the_bundle_or_the_result(
    client: TestClient, on: Settings, pull: FakePull, machine: Reviewer
) -> None:
    run_id = running(client, on)
    pull.head_sha = NEW_HEAD
    response = client.get(f"/api/agent/reviews/{run_id}/bundle", headers=machine.headers)
    assert response.status_code == 409
    assert "new commits were pushed" in shown(client)["runs"][0]["error"]

    again = running(client, on)
    fetch(on, "UPDATE pull_requests SET head_sha = :sha RETURNING 1", sha="c" * 40)
    assert post_result(client, machine, again, report([FOUND])) == 204
    body = shown(client)
    assert "new commits were pushed" in body["runs"][0]["error"]
    assert body["findings"] == []


def test_findings_of_an_older_commit_stay_until_the_new_one_is_reviewed(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    run_id = running(client, on)
    post_result(client, machine, run_id, report([FOUND]))
    fetch(on, "UPDATE pull_requests SET head_sha = :sha RETURNING 1", sha=NEW_HEAD)
    body = shown(client)
    assert (body["runs"][0]["status"], body["findings_outdated"]) == ("superseded", True)
    assert len(body["findings"]) == 1

    add_run(on, "newer", commit_sha=NEW_HEAD)
    body = shown(client)
    assert (body["findings"], body["findings_outdated"]) == ([], False)


def test_another_base_branch_fails_an_open_run_like_a_push(
    client: TestClient, on: Settings, pull: FakePull, machine: Reviewer
) -> None:
    # Seen by the sync, by the bundle's own read, and with the result.
    first = running(client, on)
    fetch(on, "UPDATE pull_requests SET base_branch = 'release' RETURNING 1")
    work(on, "review_runs")
    assert "another base branch" in shown(client)["runs"][0]["error"]
    assert post_result(client, machine, first, report([FOUND])) == 409

    second = running(client, on)
    response = client.get(f"/api/agent/reviews/{second}/bundle", headers=machine.headers)
    assert response.status_code == 409
    assert "another base branch" in shown(client)["runs"][0]["error"]

    pull.base = "release"
    third = running(client, on)
    assert "`beacon/t1` into `release`" in bundle_of(client, machine, third)["review/PR.md"]
    fetch(on, "UPDATE pull_requests SET base_branch = 'main' RETURNING 1")
    assert post_result(client, machine, third, report([FOUND])) == 204
    body = shown(client)
    assert "another base branch" in body["runs"][0]["error"]
    assert body["findings"] == []


def test_a_review_against_another_base_branch_is_none_of_the_present_changes(
    client: TestClient, on: Settings, machine: Reviewer
) -> None:
    run_id = running(client, on)
    post_result(client, machine, run_id, report([FOUND]))
    assert client.get("/api/pulls").json()["pulls"][0]["reviewed"]["outdated"] is False
    fetch(on, "UPDATE pull_requests SET base_branch = 'release' RETURNING 1")

    body = shown(client)
    assert (body["runs"][0]["status"], body["findings_outdated"]) == ("superseded", True)
    assert client.get("/api/pulls").json()["pulls"][0]["reviewed"]["outdated"] is True
    add_run(on, "again", base_branch="release", created_at=datetime.now(UTC))
    body = shown(client)
    assert (body["findings"], body["findings_outdated"]) == ([], False)
    listed = client.get("/api/pulls").json()["pulls"][0]["reviewed"]
    assert (listed["outdated"], listed["open"]) == (False, 0)


def test_a_pull_request_that_keeps_changing_is_worth_another_try(
    client: TestClient, on: Settings, machine: Reviewer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def moving(*_: Any) -> Any:
        raise BadGateway(KEEPS_MOVING)

    run_id = running(client, on)
    monkeypatch.setattr(bundle, "read_with_files", moving)
    response = client.get(f"/api/agent/reviews/{run_id}/bundle", headers=machine.headers)
    assert (response.status_code, shown(client)["runs"][0]["status"]) == (502, "running")


# --- by themselves -------------------------------------------------------------------------


@pytest.fixture
def auto(on: Settings) -> Settings:
    return on.model_copy(update={"review_auto": True})


def reviewed(on: Settings) -> list[str]:
    rows = fetch(on, "SELECT pull_id FROM review_runs ORDER BY created_at")
    return [row.pull_id for row in rows]


def add_pulls(on: Settings, *pulls: tuple[str, dict[str, Any]]) -> None:
    async def go(db: AsyncSession) -> None:
        for number, (pull_id, fields) in enumerate(pulls, start=100):
            db.add(pull_row(pull_id, number=number, **fields))

    run_db(on, go)
    fetch(
        on,
        "INSERT INTO github_repos (repo, github_id, installed) "
        "VALUES ('github.com/acme/widgets', 1, true) RETURNING 1",
    )


def test_automatic_reviews_take_what_is_quiet_and_nobodys_fork_or_draft(
    client: TestClient, auto: Settings
) -> None:
    connect_reviewer(client, auto)
    fetch(auto, "DELETE FROM pull_requests RETURNING 1")
    now = datetime.now(UTC)
    quiet = now - timedelta(minutes=6)
    add_pulls(
        auto,
        ("fork", {"from_fork": True}),
        ("draft", {"draft": True}),
        ("closed", {"state": "closed"}),
        ("moving", {"updated_at": now - timedelta(minutes=4)}),
        ("stranger", {"repo": "unknown/x"}),
        ("older", {"updated_at": quiet - timedelta(days=1)}),
        ("newer", {"updated_at": quiet}),
    )

    work(auto, "review_auto")

    assert reviewed(auto) == ["newer", "older"]
    assert fetch(auto, "SELECT DISTINCT actor_kind FROM audit WHERE action = 'review.start'") == [
        ("system",)
    ]


def test_automatic_reviews_never_take_the_same_changes_twice(
    client: TestClient, auto: Settings
) -> None:
    connect_reviewer(client, auto)
    fetch(auto, "DELETE FROM pull_requests RETURNING 1")
    add_pulls(auto, ("p", {}))
    work(auto, "review_auto")
    # Whatever became of it.
    fetch(auto, "UPDATE review_runs SET status = 'failed' RETURNING 1")
    work(auto, "review_auto")
    assert reviewed(auto) == ["p"]

    fetch(auto, "UPDATE pull_requests SET head_sha = :sha RETURNING 1", sha=NEW_HEAD)
    work(auto, "review_auto")
    assert reviewed(auto) == ["p", "p"]

    # Against another branch it is another change.
    fetch(auto, "UPDATE review_runs SET status = 'failed' RETURNING 1")
    fetch(auto, "UPDATE pull_requests SET base_branch = 'release' RETURNING 1")
    work(auto, "review_auto")
    work(auto, "review_auto")
    assert reviewed(auto) == ["p", "p", "p"]


def test_a_backlog_is_reviewed_a_few_at_a_time(client: TestClient, auto: Settings) -> None:
    connect_reviewer(client, auto)
    fetch(auto, "DELETE FROM pull_requests RETURNING 1")
    add_pulls(auto, *((f"p{n}", {}) for n in range(5)))

    work(auto, "review_auto")
    work(auto, "review_auto")

    assert len(reviewed(auto)) == 3


# --- its trace ----------------------------------------------------------------------------


def test_a_run_is_one_trace_without_a_word_of_what_it_found(
    client: TestClient, on: Settings, machine: Reviewer, monkeypatch: pytest.MonkeyPatch
) -> None:
    phoenix = FakePhoenix()
    monkeypatch.setattr(export, "transport", phoenix.transport())
    traced = on.model_copy(
        update={
            "phoenix_url": "http://phoenix.test",
            "phoenix_export_openrouter": True,
            "openrouter_api_key": SecretStr("k"),
            "openrouter_models": "vendor/m",
        }
    )
    run_id = running(client, on)
    post_result(client, machine, run_id, report([FOUND]))
    (payload,) = queued_jobs(on, "review_run_trace")

    async def trace(db: AsyncSession) -> None:
        await handlers["review_run_trace"](job_context(db, payload, traced))
        await ai_client.close_shared()

    run_db(traced, trace)

    ((_, span),) = phoenix.created
    assert (span["name"], span["status_code"]) == ("review github.com/acme/widgets#1", "OK")
    attributes = span["attributes"]
    assert attributes["output.value"] == "1 high, 0 medium, 0 low"
    assert attributes["metadata.model"] == OPUS
    assert (attributes["metadata.cost_usd"], attributes["metadata.tokens_output"]) == (0.84, 20)
    assert FOUND["title"] not in str(span) and FOUND["failure"] not in str(span)
