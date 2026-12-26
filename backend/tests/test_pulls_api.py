"""``GET /api/pulls``: the list of pull requests, from Beacon's database alone."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from tests.board_helpers import add_project, fetch
from tests.conftest import enroll_machine
from tests.fakes.github_server import FakeGitHub, make_key_pair
from tests.review_helpers import (
    HEAD,
    PULL,
    TASK,
    add_finding,
    add_pull,
    add_run,
    add_task,
    github_on,
    panel,
)

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
OLD_HEAD = "0" * 40


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub(public_key=b"")


@pytest.fixture
def gh(settings: Settings, tmp_path: Path) -> Settings:
    return github_on(settings, make_key_pair(), tmp_path)


@pytest.fixture
def client(gh: Settings, fake: FakeGitHub) -> Iterator[TestClient]:
    with panel(gh, fake) as client:
        yield client
    # The list never waits for GitHub.
    assert fake.requests == []


def pulls(client: TestClient, query: str = "") -> dict[str, Any]:
    response = client.get(f"/api/pulls{query}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def ids(body: dict[str, Any]) -> list[str]:
    return [pull["pull_id"] for pull in body["pulls"]]


def add_review(settings: Settings, review_id: str, *, sha: str = HEAD, **fields: Any) -> None:
    row = {"event": "APPROVE", "state": "submitted", "at": NOW, **fields}
    fetch(
        settings,
        "INSERT INTO code_reviews (review_id, pull_id, commit_sha, base_branch, event, state, "
        "actor_kind, actor_id, created_at) "
        "VALUES (:id, :pull, :sha, 'main', :event, :state, 'human', 'owner', :at) "
        "RETURNING 1",
        id=review_id,
        pull=PULL,
        sha=sha,
        **row,
    )


def test_the_list_is_newest_update_first_and_filtered(client: TestClient, gh: Settings) -> None:
    add_project(gh, repos=["github.com/acme/widgets"])
    add_pull(gh, "old", number=1, project_id="p1", updated_at=NOW - timedelta(days=2))
    add_pull(gh, "new", number=2, project_id="p1", updated_at=NOW)
    add_pull(gh, "done", number=3, project_id="p1", state="merged", updated_at=NOW)
    add_pull(gh, "loose", number=1, repo="github.com/acme/loose", updated_at=NOW - timedelta(1))

    assert ids(pulls(client, "?state=open")) == ["new", "loose", "old"]
    assert ids(pulls(client, "?state=merged")) == ["done"]
    assert ids(pulls(client, "?state=open&project_id=p1")) == ["new", "old"]
    assert ids(pulls(client, "?no_project=true")) == ["loose"]
    assert len(ids(pulls(client))) == 4
    body = pulls(client, "?state=open&limit=2")
    assert (ids(body), body["more"]) == (["new", "loose"], True)
    # The counts are of everything, whatever is listed.
    assert sorted(body["counts"], key=lambda c: str(c["project_id"])) == [
        {"project_id": None, "open": 1, "merged": 0, "closed": 0},
        {"project_id": "p1", "open": 2, "merged": 1, "closed": 0},
    ]


def test_a_pull_request_carries_your_newest_review(client: TestClient, gh: Settings) -> None:
    add_task(gh)
    (bare,) = pulls(client)["pulls"]
    assert (bare["task_id"], bare["review"], bare["reviewed"]) == (TASK, None, None)

    add_review(gh, "v1", event="REQUEST_CHANGES", at=NOW - timedelta(hours=1))
    add_review(gh, "v2")
    # GitHub never took this one: it says nothing about the pull request.
    add_review(gh, "v3", event="COMMENT", state="failed", at=NOW + timedelta(hours=1))
    (listed,) = pulls(client)["pulls"]
    assert (listed["review"]["event"], listed["review"]["outdated"]) == ("APPROVE", False)

    # What it approved went into another branch.
    fetch(gh, "UPDATE pull_requests SET base_branch = 'release' RETURNING 1")
    assert pulls(client)["pulls"][0]["review"]["outdated"] is True

    fetch(gh, "UPDATE pull_requests SET base_branch = 'main' RETURNING 1")
    add_pull(gh, "other", number=2, repo="github.com/acme/other")
    add_review(gh, "v4", sha=OLD_HEAD, at=NOW + timedelta(hours=2))
    by_id = {p["pull_id"]: p["review"] for p in pulls(client)["pulls"]}
    assert (by_id[PULL]["outdated"], by_id["other"]) == (True, None)


def test_a_pull_request_says_how_its_newest_reviews_stand(client: TestClient, gh: Settings) -> None:
    def stands() -> dict[str, Any]:
        (listed,) = pulls(client)["pulls"]
        return dict(listed["reviewed"])

    add_pull(gh)
    # What read file by file left no findings behind: it says nothing.
    add_run(gh, "old", brief=None, created_at=NOW)
    assert pulls(client)["pulls"][0]["reviewed"] is None

    add_run(gh, "r0", commit_sha=OLD_HEAD, created_at=NOW)
    add_finding(gh, "f0", "r0")
    counts = {"runs": 1, "open_runs": 0, "failed_runs": 0}
    assert stands() == {"state": "done", "outdated": True, "open": 1, "high": 1, **counts}

    # One commit's runs are taken together, the newest commit's only.
    add_run(gh, "r1", status="failed", created_at=NOW + timedelta(hours=1))
    assert stands() == {
        "state": "failed",
        "outdated": False,
        "open": 0,
        "high": 0,
        **counts,
        "failed_runs": 1,
    }
    add_run(gh, "r2", created_at=NOW + timedelta(hours=1))
    add_finding(gh, "f1", "r2", severity="low")
    add_finding(gh, "f2", "r2", severity="medium")
    add_finding(gh, "f3", "r2", state="dismissed", reason="no")
    assert stands() == {
        "state": "done",
        "outdated": False,
        "open": 2,
        "high": 0,
        # The other one is not forgotten: these are not all the findings there are.
        **{"runs": 2, "open_runs": 0, "failed_runs": 1},
    }
    add_run(gh, "r3", status="queued", created_at=NOW + timedelta(hours=1))
    assert (stands()["state"], stands()["open_runs"]) == ("waiting", 1)
    add_run(gh, "r4", status="queued", brief="waiting", created_at=NOW + timedelta(hours=1))
    assert (stands()["state"], stands()["open_runs"], stands()["runs"]) == ("reviewing", 2, 4)


def test_a_failed_review_counts_until_the_same_reviewer_finishes_one(
    client: TestClient, gh: Settings
) -> None:
    def failed() -> tuple[int, int]:
        """As the list counts them, which the page must agree with."""
        listed = pulls(client)["pulls"][0]["reviewed"]
        runs = client.get(f"/api/pulls/{PULL}/review/activity").json()["runs"]
        present = [r for r in runs if not r["replaced"] and r["base_branch"] == "main"]
        counted = (listed["failed_runs"], listed["runs"])
        assert counted == (sum(r["status"] == "failed" for r in present), len(present))
        return counted

    add_pull(gh)
    # The first reviewer's brief could not be written; it is still the one that gets it.
    add_run(gh, "first", model="a/m", brief="missing", status="failed", created_at=NOW)
    add_run(gh, "second", model="a/m", brief="without", created_at=NOW)
    add_run(gh, "third", model="b/m", brief="without", created_at=NOW)
    assert failed() == (1, 3)

    later = NOW + timedelta(hours=1)
    add_run(gh, "other", model="a/m", brief="without", created_at=later)
    add_run(gh, "model", model="b/m", brief="with", created_at=later)
    add_run(gh, "base", model="a/m", brief="with", base_branch="release", created_at=later)
    add_run(gh, "again", model="a/m", brief="with", status="failed", created_at=later)
    assert failed() == (2, 6)

    add_run(gh, "good", model="a/m", brief="with", created_at=later + timedelta(hours=1))
    assert failed() == (0, 5)


def test_the_present_changes_reviews_come_before_newer_ones_of_others(
    client: TestClient, gh: Settings
) -> None:
    add_pull(gh)
    add_run(gh, "present", created_at=NOW)
    add_finding(gh, "f1", "present")
    # It went to another branch and came back, or a push was taken back.
    add_run(gh, "elsewhere", base_branch="release", created_at=NOW + timedelta(hours=1))
    add_run(gh, "pushed", commit_sha=OLD_HEAD, created_at=NOW + timedelta(hours=2))

    (listed,) = pulls(client)["pulls"]
    assert (listed["reviewed"]["outdated"], listed["reviewed"]["high"]) == (False, 1)


def test_the_repositories_that_cannot_be_read_are_named(client: TestClient, gh: Settings) -> None:
    add_project(gh, repos=["github.com/acme/private"])
    fetch(
        gh,
        "INSERT INTO github_repos (repo, installed, error) VALUES "
        "('github.com/acme/widgets', true, NULL), "
        "('github.com/acme/private', false, 'not installed'), "
        # Nobody's, with nothing open: nobody misses it.
        "('github.com/acme/forgotten', false, 'not installed') RETURNING 1",
    )

    assert pulls(client)["unreachable"] == [
        {"repo": "github.com/acme/private", "project_id": "p1", "reason": "not installed"}
    ]


def test_an_open_pull_request_nobody_can_read_is_listed_but_is_not_work(
    client: TestClient, gh: Settings
) -> None:
    add_pull(gh, "here", number=1)
    add_pull(gh, "left", number=2, repo="github.com/acme/left")
    add_pull(gh, "failing", number=3, repo="github.com/acme/failing")
    add_pull(gh, "stray", number=4, repo="unknown/t9", url="")
    fetch(
        gh,
        "INSERT INTO github_repos (repo, installed, error) VALUES "
        "('github.com/acme/widgets', true, NULL), "
        "('github.com/acme/left', false, 'not installed'), "
        # For now only: its pull requests are still there.
        "('github.com/acme/failing', true, 'HTTP 502') RETURNING 1",
    )

    body = pulls(client, "?state=open")

    assert {p["pull_id"]: (p["repo"], p["readable"]) for p in body["pulls"]} == {
        "here": ("github.com/acme/widgets", True),
        "left": ("github.com/acme/left", False),
        "failing": ("github.com/acme/failing", True),
        "stray": (None, False),
    }
    assert [c["open"] for c in body["counts"]] == [2]
    assert [r["repo"] for r in body["unreachable"]] == [
        "github.com/acme/failing",
        "github.com/acme/left",
    ]


def test_with_github_off_the_list_says_so(settings: Settings, fake: FakeGitHub) -> None:
    add_pull(settings)

    with panel(settings, fake) as client:
        body = pulls(client)

    assert body["github_enabled"] is False
    assert ids(body) == [PULL]


def test_the_list_needs_the_panel_login(client: TestClient) -> None:
    token = enroll_machine(client)
    client.cookies.clear()

    assert client.get("/api/pulls").status_code == 401
    machine = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/pulls", headers=machine).status_code == 401


@pytest.mark.parametrize("query", ["?limit=0", "?limit=501", "?state=draft"])
def test_a_filter_out_of_bounds_is_422(client: TestClient, query: str) -> None:
    assert client.get(f"/api/pulls{query}").status_code == 422
