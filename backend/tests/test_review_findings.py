"""What the operator does with findings: dismiss, reopen, send, and what an
open high one stands in the way of (reviews/findings.py, submit.py, merge.py)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from tests.board_helpers import fetch
from tests.fakes.github_server import FakeGitHub, FakePull, make_key_pair
from tests.review_helpers import (
    HEAD,
    REVIEW_URL,
    SLUG,
    TASK,
    add_finding,
    add_pull,
    add_run,
    add_task,
    audit_actions,
    github_on,
    open_pull,
    panel,
)


@pytest.fixture
def key_pair() -> tuple[bytes, bytes]:
    return make_key_pair()


@pytest.fixture
def fake(key_pair: tuple[bytes, bytes]) -> FakeGitHub:
    return FakeGitHub(public_key=key_pair[1])


@pytest.fixture
def on(settings: Settings, key_pair: tuple[bytes, bytes], tmp_path: Path) -> Settings:
    on = github_on(settings, key_pair, tmp_path)
    add_task(on)
    add_run(on, "r1")
    return on


@pytest.fixture
def pull(fake: FakeGitHub) -> FakePull:
    return open_pull(fake)


@pytest.fixture
def client(on: Settings, fake: FakeGitHub, pull: FakePull) -> Iterator[TestClient]:
    with panel(on, fake) as client:
        yield client


def submit(client: TestClient, event: str, **fields: Any) -> Any:
    shown = {"head_sha": HEAD, "base_branch": "main"}
    return client.post(f"{REVIEW_URL}/submit", json={**shown, "event": event, **fields})


def dismiss(client: TestClient, finding_id: str, reason: str = "") -> Any:
    return client.post(f"{REVIEW_URL}/findings/{finding_id}/dismiss", json={"reason": reason})


def test_an_approval_waits_until_every_high_finding_is_answered(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    add_finding(on, "f1", "r1")
    add_finding(on, "f2", "r1", severity="medium")

    refused = submit(client, "APPROVE")
    assert (refused.status_code, refused.json()["code"]) == (409, "open_findings")
    assert (fake.repo(SLUG).reviews, fetch(on, "SELECT 1 FROM code_reviews")) == ([], [])

    # A high one needs a reason, and one with only blanks is none.
    assert dismiss(client, "f1", "  ").status_code == 422
    dismissed = dismiss(client, "f1", "  The caller never passes an empty name.  ")
    assert (dismissed.json()["state"], dismissed.json()["reason"]) == (
        "dismissed",
        "The caller never passes an empty name.",
    )
    # Only high ones stand in the way.
    assert submit(client, "APPROVE").status_code == 200
    assert audit_actions(on).count("review.finding") == 1


def test_a_dismissal_can_be_taken_back(client: TestClient, on: Settings) -> None:
    add_finding(on, "f1", "r1")
    dismiss(client, "f1", "Wrong.")

    reopened = client.post(f"{REVIEW_URL}/findings/f1/reopen")

    assert (reopened.json()["state"], reopened.json()["reason"]) == ("open", None)
    assert submit(client, "APPROVE").status_code == 409


def test_findings_of_other_changes_or_an_unfinished_run_do_not_count(
    client: TestClient, on: Settings
) -> None:
    add_run(on, "older", commit_sha="0" * 40)
    add_finding(on, "f1", "older")
    add_run(on, "elsewhere", base_branch="release")
    add_finding(on, "f3", "elsewhere")
    add_run(on, "failed", status="failed")
    add_finding(on, "f2", "failed")

    assert submit(client, "APPROVE").status_code == 200


def test_a_high_finding_after_the_approval_stops_the_merge(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    submit(client, "APPROVE")
    add_run(on, "r2")
    add_finding(on, "f1", "r2")

    offered = client.get(REVIEW_URL).json()["merge"]
    refused = client.post(f"{REVIEW_URL}/merge", json={"head_sha": HEAD, "base_branch": "main"})

    assert (offered["available"], refused.status_code) == (False, 409)
    assert offered["reason"] == refused.json()["detail"]
    dismiss(client, "f1", "Accepted for now.")
    assert client.get(REVIEW_URL).json()["merge"]["available"] is True


def test_a_request_for_changes_takes_the_ticked_findings_along(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    add_finding(on, "in", "r1", failure="Ask @alice about #12.")
    add_finding(on, "out", "r1", severity="medium", file="src/other.py", line=3, title="Unused")
    add_finding(on, "left", "r1", severity="low", title="Not ticked")

    sent = submit(client, "REQUEST_CHANGES", body="Two things.", finding_ids=["out", "in"])

    assert sent.status_code == 200, sent.text
    (review,) = fake.repo(SLUG).reviews
    (comment,) = review["comments"]
    # On its line when the diff has it; a model's words notify nobody.
    assert (comment["path"], comment["line"], comment["side"]) == ("src/app.py", 11, "RIGHT")
    assert "Wrong greeting" in comment["body"]
    assert "@alice" not in comment["body"] and "#12" not in comment["body"]
    # Else in the text, after the operator's own.
    assert review["body"].startswith("Two things.\n\n`src/other.py:3`: **Unused**")
    assert "Not ticked" not in str(review)
    findings = client.get(f"{REVIEW_URL}/activity").json()["findings"]
    review_id = sent.json()["review_id"]
    assert {f["finding_id"]: (f["state"], f["review_id"]) for f in findings} == {
        "in": ("open", review_id),
        "out": ("open", review_id),
        "left": ("open", None),
    }


def test_nothing_a_reviewer_writes_notifies_or_links_on_github(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    failure = "See GH-12, https://github.com/acme/other/issues/7 and acme/other#7."
    add_finding(on, "f1", "r1", file="src/@octocat/#9.py", line=3, failure=failure)

    assert submit(client, "REQUEST_CHANGES", finding_ids=["f1"]).status_code == 200

    body = fake.repo(SLUG).reviews[0]["body"]
    for live in ("@octocat", "#9", "GH-12", "issues/7", "#7"):
        assert live not in body
    # A reader sees the same words.
    assert failure in body.replace("\u200d", "")


def test_findings_are_enough_to_ask_for_changes(client: TestClient, on: Settings) -> None:
    add_finding(on, "f1", "r1")
    assert submit(client, "REQUEST_CHANGES").status_code == 422
    assert submit(client, "REQUEST_CHANGES", finding_ids=["f1"]).status_code == 200


def test_only_open_findings_go_and_only_with_a_request_for_changes(
    client: TestClient, on: Settings, fake: FakeGitHub
) -> None:
    add_finding(on, "f1", "r1", severity="low")
    assert submit(client, "COMMENT", body="x", finding_ids=["f1"]).status_code == 422
    dismiss(client, "f1")

    add_run(on, "elsewhere", base_branch="release")
    add_finding(on, "f2", "elsewhere")

    for finding_ids in (["f1"], ["f2"], ["unknown"]):
        refused = submit(client, "REQUEST_CHANGES", body="x", finding_ids=finding_ids)
        assert (refused.status_code, refused.json()["code"]) == (409, "findings_changed")
    assert fake.repo(SLUG).reviews == []


def test_a_finding_is_reached_through_its_own_pull_request_only(
    client: TestClient, on: Settings
) -> None:
    add_pull(on, "pull-2", number=2)
    add_run(on, "r2", pull_id="pull-2")
    add_finding(on, "f2", "r2")

    assert dismiss(client, "f2", "x").status_code == 404
    assert client.post(f"{REVIEW_URL}/findings/f2/reopen").status_code == 404
    assert fetch(on, "SELECT task_id FROM tasks")[0].task_id == TASK
