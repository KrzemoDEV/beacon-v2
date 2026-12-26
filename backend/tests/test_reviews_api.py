"""The review page's API: a pull request with or without a task, its
line-comment drafts, the submitted review, the merge, and questions to the
session that did the work. GitHub is
the fake GitHub API, never the real one."""

import asyncio
import contextlib
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.domain.reviews import CommentSide, ReviewEvent, work_branch
from beacon.errors import Conflict
from beacon.github.client import GitHubClient, SubmittedReview
from beacon.reviews import drafts, submit
from beacon.reviews.drafts import DraftIn
from beacon.reviews.submit import PENDING_STALE_AFTER, STALE_PENDING_ERROR, SubmitIn
from tests.board_helpers import fetch, race_a_delete
from tests.conftest import enroll_machine, live_stream
from tests.fakes.github_server import MERGED_AT, FakeFile, FakeGitHub, FakePull, make_key_pair
from tests.review_helpers import (
    HEAD,
    PULL,
    REVIEW_MODEL,
    REVIEW_URL,
    SLUG,
    TASK,
    add_assignment,
    add_pull,
    add_task,
    audit_actions,
    draft,
    get_pull,
    get_task,
    github_on,
    open_pull,
    panel,
    review_ai_on,
)

URL = REVIEW_URL
NEW_HEAD = "b" * 40
# What the page showed: a verdict and a merge name it.
SHOWN = {"head_sha": HEAD, "base_branch": "main"}
SHOWN_NEW = {**SHOWN, "head_sha": NEW_HEAD}


@pytest.fixture
def key_pair() -> tuple[bytes, bytes]:
    return make_key_pair()


@pytest.fixture
def fake(key_pair: tuple[bytes, bytes]) -> FakeGitHub:
    fake = FakeGitHub(public_key=key_pair[1])
    fake.repo(SLUG)
    return fake


@pytest.fixture
def gh(settings: Settings, key_pair: tuple[bytes, bytes], tmp_path: Path) -> Settings:
    return github_on(settings, key_pair, tmp_path).model_copy(update={"directives_enabled": True})


@pytest.fixture
def pull(fake: FakeGitHub) -> FakePull:
    return open_pull(fake)


@pytest.fixture
def client(gh: Settings, fake: FakeGitHub, pull: FakePull) -> Iterator[TestClient]:
    add_task(gh)
    with panel(gh, fake) as client:
        yield client


def pull_json(pull: FakePull) -> dict[str, Any]:
    """The fake's answer to GET pulls/{n}, for a scripted exchange."""
    return {
        "number": pull.number,
        "html_url": f"https://github.com/{SLUG}/pull/{pull.number}",
        "state": "open",
        "title": pull.title,
        "body": "",
        "created_at": pull.created_at,
        "updated_at": pull.updated_at,
        "merged_at": None,
        "head": {"ref": pull.head, "sha": pull.head_sha, "repo": {"id": 1, "full_name": SLUG}},
        "base": {"ref": pull.base, "sha": "0" * 40, "repo": {"id": 1, "full_name": SLUG}},
    }


def comment_rows(settings: Settings) -> list[Any]:
    return fetch(
        settings,
        "SELECT comment_id, state, commit_sha, review_id, submitted_at, body "
        "FROM review_comments ORDER BY created_at",
    )


def review_rows(settings: Settings) -> list[Any]:
    return fetch(
        settings,
        "SELECT review_id, state, event, body, github_review_id, github_url, error, "
        "commit_sha FROM code_reviews ORDER BY created_at",
    )


# --- the page ------------------------------------------------------------------------


def test_the_review_shows_the_files_and_their_commentable_lines(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    response = client.get(URL)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pr"] == {
        "pull_id": PULL,
        "task_id": TASK,
        "repo": "github.com/acme/widgets",
        "number": pull.number,
        "project_id": None,
        "title": "work",
        "author": "octocat",
        "url": f"https://github.com/{SLUG}/pull/{pull.number}",
        "state": "open",
        "draft": False,
        "from_fork": False,
        "base_branch": "main",
        "head_branch": work_branch(TASK),
        "head_sha": HEAD,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "merged_at": None,
    }
    app_py, logo = body["files"]
    assert app_py["path"] == "src/app.py"
    assert app_py["commentable"] == {"LEFT": [10, 11, 12, 13], "RIGHT": [10, 11, 12, 13, 14]}
    assert logo["patch"] is None
    assert logo["commentable"] == {"LEFT": [], "RIGHT": []}
    assert body["files_cut"] is False
    assert (body["comments"], body["reviews"], body["runs"]) == ([], [], [])
    assert body["consult_session_id"] is None


def test_viewing_stores_what_github_says_now(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    pull.head_sha = NEW_HEAD
    pull.title = "Renamed"

    assert client.get(URL).json()["pr"]["head_sha"] == NEW_HEAD

    stored = get_pull(gh)
    assert (stored.head_sha, stored.title) == (NEW_HEAD, "Renamed")
    # The task shows its pull request's head, from the same row.
    assert client.get(f"/api/tasks/{TASK}").json()["pr_head_sha"] == NEW_HEAD


def test_with_github_off_the_review_is_409(
    settings: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    add_task(settings)

    with panel(settings, fake) as client:
        response = client.get(URL)

    assert response.status_code == 409
    assert response.json()["code"] == "github_off"
    assert "GitHub is off" in response.json()["detail"]
    assert fake.api_requests() == []


def test_an_unknown_pull_request_is_404(client: TestClient) -> None:
    assert client.get("/api/pulls/nope/review").status_code == 404
    # The review is the pull request's, not the task's.
    assert client.get(f"/api/tasks/{TASK}/review").status_code == 404


def test_github_failing_is_502_with_its_message(client: TestClient, fake: FakeGitHub) -> None:
    fake.down = True

    response = client.get(URL)

    assert response.status_code == 502
    assert "GitHub" in response.json()["detail"]


# --- drafts ---------------------------------------------------------------------------


def test_a_draft_is_anchored_to_the_current_head(client: TestClient, gh: Settings) -> None:
    created = draft(client, 11, "LEFT", body="Why was this print removed?")

    assert created["state"] == "draft"
    assert created["author_kind"] == "human"
    assert (created["path"], created["line"], created["side"]) == ("src/app.py", 11, "LEFT")
    assert created["commit_sha"] == HEAD
    assert created["outdated"] is False
    listed = client.get(URL).json()["comments"]
    assert [c["comment_id"] for c in listed] == [created["comment_id"]]


@pytest.mark.parametrize(
    ("path", "line", "side"),
    [
        ("src/app.py", 99, "RIGHT"),
        ("src/app.py", 14, "LEFT"),
        ("logo.png", 1, "RIGHT"),
        ("not/in/the/pull.py", 1, "RIGHT"),
    ],
    ids=["line-outside-the-diff", "wrong-side", "binary-file", "file-not-in-the-pull"],
)
def test_a_line_github_would_refuse_is_422(
    client: TestClient, gh: Settings, path: str, line: int, side: str
) -> None:
    body = {"path": path, "line": line, "side": side, "body": "x"}

    response = client.post(f"{URL}/comments", json=body)

    assert response.status_code == 422
    assert comment_rows(gh) == []


@pytest.mark.parametrize(
    "body",
    [
        {"path": "src/app.py", "line": 11, "side": "RIGHT", "body": ""},
        {"path": "src/app.py", "line": 11, "side": "RIGHT", "body": "x" * 10_001},
        {"path": "src/app.py", "line": 11, "side": "RIGHT", "body": "a\x00b"},
        {"path": "src/app.py", "line": 0, "side": "RIGHT", "body": "x"},
        {"path": "src/app.py", "line": 11, "side": "UP", "body": "x"},
        {"path": "x" * 1001, "line": 11, "side": "RIGHT", "body": "x"},
        {"path": "src/app.py", "line": 11, "side": "RIGHT", "body": "x", "extra": 1},
    ],
    ids=["blank", "too-long", "nul", "line-zero", "bad-side", "path-too-long", "extra-field"],
)
def test_invalid_draft_input_is_422(client: TestClient, gh: Settings, body: dict[str, Any]) -> None:
    assert client.post(f"{URL}/comments", json=body).status_code == 422
    assert comment_rows(gh) == []


def test_a_draft_can_be_edited_and_discarded(client: TestClient, gh: Settings) -> None:
    created = draft(client)
    comment_url = f"{URL}/comments/{created['comment_id']}"

    edited = client.patch(comment_url, json={"body": "Call it `message`."})
    discarded = client.delete(comment_url)

    assert edited.status_code == 200, edited.text
    assert edited.json()["body"] == "Call it `message`."
    assert discarded.status_code == 204
    assert client.get(URL).json()["comments"] == []
    assert [row.state for row in comment_rows(gh)] == ["discarded"]


def test_open_panels_are_told_which_pull_request_changed(client: TestClient) -> None:
    with live_stream(client) as next_message:
        draft(client)

        frames = [next_message()]
        while frames[-1] != {"type": "pull", "pull_ids": [PULL]}:
            frames.append(next_message())


def test_a_discarded_comment_cannot_be_edited(client: TestClient) -> None:
    created = draft(client)
    comment_url = f"{URL}/comments/{created['comment_id']}"
    client.delete(comment_url)

    assert client.patch(comment_url, json={"body": "again"}).status_code == 409
    assert client.delete(comment_url).status_code == 409


def test_an_unknown_comment_is_404(client: TestClient) -> None:
    assert client.patch(f"{URL}/comments/nope", json={"body": "x"}).status_code == 404
    assert client.delete(f"{URL}/comments/nope").status_code == 404


def test_a_draft_on_an_old_head_is_shown_outdated(client: TestClient, pull: FakePull) -> None:
    created = draft(client)
    pull.head_sha = NEW_HEAD

    listed = client.get(URL).json()["comments"]

    assert [(c["comment_id"], c["outdated"]) for c in listed] == [(created["comment_id"], True)]


def test_a_merged_pull_request_shows_when_it_was_merged(client: TestClient, pull: FakePull) -> None:
    assert client.get(URL).json()["pr"]["merged_at"] is None

    pull.merged = True
    body = client.get(URL).json()

    assert (body["pr"]["state"], body["pr"]["merged_at"]) == ("merged", "2026-01-01T00:00:00Z")


def test_a_file_without_a_patch_says_why(
    client: TestClient, fake: FakeGitHub, pull: FakePull
) -> None:
    fake.repo(SLUG).files[pull.number] += [
        FakeFile("data/huge.json", additions=40_000, deletions=2, patch=None),
        FakeFile("docs/new.md", status="renamed", additions=0, deletions=0, patch=None),
    ]

    files = {f["path"]: f for f in client.get(URL).json()["files"]}

    assert files["logo.png"]["no_patch"] == "binary"
    assert files["data/huge.json"]["no_patch"] == "too_large"
    # A rename with no changed line is no binary file; a file with a patch has a reason to show.
    assert files["docs/new.md"]["no_patch"] is None
    assert files["src/app.py"]["no_patch"] is None


# --- activity: Beacon's own records, without GitHub ----------------------------------


def add_run(settings: Settings, run_id: str, status: str, *, progress_ago: timedelta) -> None:
    fetch(
        settings,
        "INSERT INTO review_runs (run_id, pull_id, commit_sha, model, status, "
        "created_at, started_at) VALUES (:id, :pull, :sha, 'm', :status, "
        "now() - CAST(:ago AS interval), now() - CAST(:ago AS interval)) RETURNING 1",
        id=run_id,
        pull=PULL,
        sha=HEAD,
        status=status,
        ago=progress_ago,
    )


def test_the_activity_is_read_without_a_call_to_github(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    current = draft(client, 11, body="Stays current.")
    add_run(gh, "r1", "running", progress_ago=timedelta(minutes=1))
    client.post(
        f"{URL}/submit",
        json={**SHOWN, "event": "COMMENT", "body": "Sent."},
    )
    made_before = len(fake.requests)

    response = client.get(f"{URL}/activity")

    assert response.status_code == 200, response.text
    assert len(fake.requests) == made_before
    body = response.json()
    assert set(body) == {"comments", "reviews", "runs"}
    assert [(c["comment_id"], c["state"]) for c in body["comments"]] == [
        (current["comment_id"], "submitted")
    ]
    assert [r["event"] for r in body["reviews"]] == ["COMMENT"]
    assert [(r["run_id"], r["status"]) for r in body["runs"]] == [("r1", "running")]


def test_the_activity_marks_a_draft_outdated_against_the_stored_head(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    created = draft(client)
    assert client.get(f"{URL}/activity").json()["comments"][0]["outdated"] is False

    # The poll (or a page view) stores the new head; the activity needs no GitHub for it.
    fetch(gh, "UPDATE pull_requests SET head_sha = :sha RETURNING 1", sha=NEW_HEAD)
    made_before = len(fake.requests)
    (comment,) = client.get(f"{URL}/activity").json()["comments"]

    assert (comment["comment_id"], comment["outdated"]) == (created["comment_id"], True)
    assert len(fake.requests) == made_before


def test_the_activity_of_an_unknown_pull_request_is_404(client: TestClient) -> None:
    assert client.get("/api/pulls/nope/review/activity").status_code == 404


# --- can a model review be started? ----------------------------------------------------


@pytest.fixture
def modelled(gh: Settings, fake: FakeGitHub, pull: FakePull) -> Iterator[TestClient]:
    """The panel with the review model set up."""
    on = review_ai_on(gh)
    add_task(on)
    with panel(on, fake) as client:
        yield client


def model_review(client: TestClient) -> dict[str, Any]:
    out: dict[str, Any] = client.get(URL).json()["model_review"]
    return out


AVAILABLE = {
    "available": True,
    "reason": None,
    "model": REVIEW_MODEL,
    "models": [REVIEW_MODEL],
    "remote_models": [],
}


def test_a_model_review_is_available_when_nothing_stands_in_the_way(modelled: TestClient) -> None:
    assert model_review(modelled) == AVAILABLE


def test_without_a_review_model_the_page_says_so_with_the_words_of_the_refusal(
    client: TestClient, gh: Settings
) -> None:
    unavailable = model_review(client)
    refusal = client.post(f"{URL}/model-run")

    assert unavailable["available"] is False
    assert unavailable["reason"] == refusal.json()["detail"]
    assert refusal.json()["code"] == "review_model_off"


def test_an_open_run_makes_a_model_review_unavailable_unless_it_was_lost(
    modelled: TestClient, gh: Settings
) -> None:
    add_run(gh, "r1", "running", progress_ago=timedelta(minutes=5))
    page = model_review(modelled)
    refusal = modelled.post(f"{URL}/model-run")

    assert page["available"] is False
    assert page["reason"] == refusal.json()["detail"]
    assert refusal.json()["code"] == "run_open"

    # A run without progress for hours is given up by the next start: available.
    fetch(gh, "UPDATE review_runs SET started_at = now() - interval '3 hours' RETURNING 1")
    assert model_review(modelled) == AVAILABLE


def test_a_finished_run_does_not_stand_in_the_way(modelled: TestClient, gh: Settings) -> None:
    add_run(gh, "r1", "done", progress_ago=timedelta(minutes=5))

    assert model_review(modelled)["available"] is True


# --- a merged pull request takes no review --------------------------------------------------


def test_a_merged_pull_request_takes_no_model_run_and_says_so_before_the_click(
    modelled: TestClient, gh: Settings, pull: FakePull
) -> None:
    pull.merged = True
    page = model_review(modelled)  # the view also stores the merge

    response = modelled.post(f"{URL}/model-run")

    assert page["available"] is False
    assert page["reason"] == response.json()["detail"]
    assert (response.status_code, response.json()["code"]) == (409, "pull_request_merged")
    assert fetch(gh, "SELECT count(*) FROM review_runs")[0][0] == 0
    assert fetch(gh, "SELECT count(*) FROM jobs")[0][0] == 0


def test_a_merged_pull_request_takes_no_submit_and_nothing_is_sent(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    created = draft(client)
    pull.merged = True

    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})

    assert (response.status_code, response.json()["code"]) == (409, "pull_request_merged")
    assert fake.repo(SLUG).reviews == []
    assert review_rows(gh) == []
    assert [(c.comment_id, c.state) for c in comment_rows(gh)] == [(created["comment_id"], "draft")]


def test_a_closed_unmerged_pull_request_can_still_be_reviewed(
    client: TestClient, fake: FakeGitHub, pull: FakePull
) -> None:
    pull.state = "closed"

    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})

    assert response.status_code == 200, response.text


def test_a_push_while_the_page_is_read_shows_the_new_commit_with_its_files(
    client: TestClient, fake: FakeGitHub, pull: FakePull
) -> None:
    def push() -> None:
        pull.head_sha = NEW_HEAD
        fake.repo(SLUG).files[pull.number] = [FakeFile("new.py")]

    fake.before_files.append(push)

    body = client.get(URL).json()

    assert body["pr"]["head_sha"] == NEW_HEAD
    assert [f["path"] for f in body["files"]] == ["new.py"]


def test_a_pull_request_that_keeps_moving_is_not_shown(
    client: TestClient, fake: FakeGitHub, pull: FakePull
) -> None:
    """Files of one commit under the name of another would be approved unread."""

    def push() -> None:
        pull.head_sha = NEW_HEAD

    def retarget() -> None:
        pull.base = "release"

    fake.before_files.extend([push, retarget])

    response = client.get(URL)

    assert response.status_code == 502
    assert "changed while" in response.json()["detail"]
    assert client.get(URL).json()["pr"]["base_branch"] == "release"


# --- submitting ----------------------------------------------------------------------


def test_submit_posts_the_current_heads_drafts_as_one_review(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    old = draft(client, 11, body="On the old head.")
    pull.head_sha = NEW_HEAD
    first = draft(client, 12, body="Print once.")
    second = draft(client, 11, "LEFT", body="Keep the old print?")

    response = client.post(
        f"{URL}/submit",
        json={
            "base_branch": "main",
            "head_sha": NEW_HEAD,
            "event": "REQUEST_CHANGES",
            "body": "Two things, @team.",
        },
    )

    assert response.status_code == 200, response.text
    sent = fake.repo(SLUG).reviews
    assert len(sent) == 1
    assert sent[0]["commit_id"] == NEW_HEAD
    assert sent[0]["event"] == "REQUEST_CHANGES"
    # The operator's own text goes as written.
    assert sent[0]["body"] == "Two things, @team."
    assert sent[0]["comments"] == [
        {"path": "src/app.py", "line": 12, "side": "RIGHT", "body": "Print once."},
        {"path": "src/app.py", "line": 11, "side": "LEFT", "body": "Keep the old print?"},
    ]
    review = response.json()
    assert review["state"] == "submitted"
    assert review["github_review_id"] == 1001
    assert review["github_url"] == f"https://github.com/{SLUG}/pull/1#pullrequestreview-1001"
    states = {row.comment_id: (row.state, row.review_id) for row in comment_rows(gh)}
    assert states == {
        old["comment_id"]: ("draft", None),
        first["comment_id"]: ("submitted", review["review_id"]),
        second["comment_id"]: ("submitted", review["review_id"]),
    }
    (stored,) = review_rows(gh)
    assert (stored.state, stored.commit_sha, stored.github_review_id) == (
        "submitted",
        NEW_HEAD,
        1001,
    )


def test_a_submitted_comment_cannot_be_edited(client: TestClient) -> None:
    created = draft(client)
    client.post(f"{URL}/submit", json={**SHOWN, "event": "COMMENT"})

    response = client.patch(f"{URL}/comments/{created['comment_id']}", json={"body": "later"})

    assert response.status_code == 409


def test_mentions_in_a_model_draft_are_made_inert(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    created = draft(client, body="Ask @alice about #12.")
    fetch(
        gh,
        "UPDATE review_comments SET author_kind = 'reviewer_model' WHERE comment_id = :id "
        "RETURNING 1",
        id=created["comment_id"],
    )

    assert client.post(f"{URL}/submit", json={**SHOWN, "event": "COMMENT"}).status_code == 200

    (sent,) = fake.repo(SLUG).reviews[0]["comments"]
    assert sent["body"] == "Ask @\u200dalice about #\u200d12."


def test_a_push_after_the_page_was_read_stops_the_submit(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    """The verdict is about the code the operator saw, not what replaced it."""
    created = draft(client)
    shown = client.get(URL).json()["pr"]["head_sha"]
    pull.head_sha = NEW_HEAD

    response = client.post(f"{URL}/submit", json={**SHOWN, "head_sha": shown, "event": "APPROVE"})

    assert (response.status_code, response.json()["code"]) == (409, "head_moved")
    assert fake.repo(SLUG).reviews == []
    assert review_rows(gh) == []
    assert [(c.comment_id, c.state) for c in comment_rows(gh)] == [(created["comment_id"], "draft")]
    # Read again, it can be approved.
    shown = client.get(URL).json()["pr"]["head_sha"]
    response = client.post(f"{URL}/submit", json={**SHOWN, "head_sha": shown, "event": "APPROVE"})
    assert response.status_code == 200, response.text
    assert fake.repo(SLUG).reviews[0]["commit_id"] == NEW_HEAD


def test_a_verdict_must_name_the_commit_it_is_about(client: TestClient, fake: FakeGitHub) -> None:
    assert client.post(f"{URL}/submit", json={"event": "APPROVE"}).status_code == 422
    assert client.post(f"{URL}/merge").status_code == 422
    assert fake.repo(SLUG).reviews == []


@pytest.mark.parametrize("event", ["COMMENT", "REQUEST_CHANGES"])
def test_an_empty_review_that_github_needs_text_for_is_422(
    client: TestClient, gh: Settings, fake: FakeGitHub, event: str
) -> None:
    response = client.post(f"{URL}/submit", json={**SHOWN, "event": event})

    assert response.status_code == 422
    assert fake.repo(SLUG).reviews == []
    assert review_rows(gh) == []


def test_an_approval_needs_no_text(client: TestClient, fake: FakeGitHub) -> None:
    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})

    assert response.status_code == 200, response.text
    assert fake.repo(SLUG).reviews[0]["event"] == "APPROVE"
    assert "body" not in fake.repo(SLUG).reviews[0]


def test_a_refused_review_is_stored_as_failed_and_the_drafts_stay(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    created = draft(client)
    fake.scripted.extend(
        [
            (200, pull_json(pull), {}),
            (422, {"message": "Validation Failed: line could not be resolved"}, {}),
        ]
    )

    response = client.post(
        f"{URL}/submit",
        json={**SHOWN, "event": "COMMENT", "body": "See inline."},
    )

    assert response.status_code == 502
    assert "line could not be resolved" in response.json()["detail"]
    (stored,) = review_rows(gh)
    assert stored.state == "failed"
    assert "line could not be resolved" in stored.error
    assert stored.github_review_id is None
    assert [(row.comment_id, row.state) for row in comment_rows(gh)] == [
        (created["comment_id"], "draft")
    ]
    assert client.get(URL).json()["reviews"][0]["state"] == "failed"


def add_pending(settings: Settings, *, ago: timedelta) -> None:
    """A review some other submit is sending (or was, when it died)."""
    fetch(
        settings,
        "INSERT INTO code_reviews (review_id, pull_id, commit_sha, event, state, "
        "actor_kind, actor_id, created_at) VALUES ('r-other', :pull, :sha, 'COMMENT', "
        "'pending', 'human', 'owner', now() - CAST(:ago AS interval)) RETURNING 1",
        pull=PULL,
        sha=HEAD,
        ago=ago,
    )


def test_a_submit_while_another_is_in_flight_is_409_and_sends_nothing(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    created = draft(client)
    add_pending(gh, ago=timedelta(seconds=5))

    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "COMMENT"})

    assert response.status_code == 409
    assert response.json()["code"] == "submit_in_flight"
    assert "being submitted" in response.json()["detail"]
    assert fake.repo(SLUG).reviews == []
    assert [row.state for row in review_rows(gh)] == ["pending"]
    assert [(row.comment_id, row.state) for row in comment_rows(gh)] == [
        (created["comment_id"], "draft")
    ]


def test_a_pending_review_of_a_dead_submit_does_not_block_the_next(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    draft(client)
    add_pending(gh, ago=PENDING_STALE_AFTER + timedelta(minutes=1))

    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "COMMENT"})

    assert response.status_code == 200, response.text
    assert len(fake.repo(SLUG).reviews) == 1
    states = {row.review_id: (row.state, row.error) for row in review_rows(gh)}
    assert states == {
        "r-other": ("failed", STALE_PENDING_ERROR),
        response.json()["review_id"]: ("submitted", None),
    }


def test_two_submits_at_once_post_one_review(
    client: TestClient, gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft(client)
    github = GitHubClient(gh, transport=fake.transport())
    send = github.submit_review
    request = SubmitIn(event=ReviewEvent.COMMENT, head_sha=HEAD, base_branch="main")

    async def race() -> list[str]:
        refused = asyncio.Event()

        async def held(*args: Any, **kwargs: Any) -> SubmittedReview:
            # The submit that got through waits at GitHub's door until the
            # other one is answered, so both are in flight together. Were
            # both let through, each would post after the timeout.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(refused.wait(), timeout=5)
            return await send(*args, **kwargs)

        monkeypatch.setattr(github, "submit_review", held)
        engine = create_engine(gh.database_url)
        sessions = create_session_factory(engine)

        async def one() -> str:
            async with sessions() as db:
                try:
                    review = await submit.submit(db, OWNER, github, PULL, request, settings=gh)
                except Conflict:
                    refused.set()
                    return "refused"
                await db.commit()
                return review.state

        try:
            return list(await asyncio.gather(one(), one()))
        finally:
            await github.close()
            await engine.dispose()

    outcomes = asyncio.run(race())

    assert sorted(outcomes) == ["refused", "submitted"]
    assert len(fake.repo(SLUG).reviews) == 1
    assert [row.state for row in review_rows(gh)] == ["submitted"]


def test_a_draft_added_while_the_task_is_deleted_stays_on_the_pull_request(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    github = GitHubClient(gh, transport=fake.transport())
    body = DraftIn(path="src/app.py", line=11, side=CommentSide.RIGHT, body="Why?")

    async def add(db: AsyncSession) -> None:
        try:
            await drafts.add_draft(db, OWNER, github, PULL, body, settings=gh)
        finally:
            await github.close()

    raised = race_a_delete(gh, TASK, add)

    assert raised is None, raised
    page = client.get(URL).json()
    assert page["pr"]["task_id"] is None
    assert [c["body"] for c in page["comments"]] == ["Why?"]


# --- consulting the session -------------------------------------------------------------


def test_a_question_goes_to_the_session_that_last_held_the_task(
    client: TestClient, gh: Settings
) -> None:
    add_assignment(gh, "s-old", claimed_ago=timedelta(hours=3), assignment_id="a1")
    add_assignment(gh, "s-last", claimed_ago=timedelta(hours=1), assignment_id="a2")

    response = client.post(
        f"{URL}/consult",
        json={"path": "src/app.py", "line": 12, "question": "Why print twice?"},
    )

    assert response.status_code == 201, response.text
    answer = response.json()
    assert answer["session_id"] == "s-last"
    (row,) = fetch(
        gh,
        "SELECT directive_id, session_id, kind, payload FROM directives",
    )
    assert (row.directive_id, row.session_id, row.kind) == (
        answer["message_id"],
        "s-last",
        "operator_message",
    )
    assert row.payload["text"] == (
        f"About src/app.py:12 on branch {work_branch(TASK)} (PR #1): Why print twice?"
    )
    assert client.get(URL).json()["consult_session_id"] == "s-last"


def test_a_question_about_a_whole_file_names_no_line(client: TestClient, gh: Settings) -> None:
    add_assignment(gh, "s1", claimed_ago=timedelta(hours=1), assignment_id="a1")

    response = client.post(f"{URL}/consult", json={"path": "logo.png", "question": "Why?"})

    assert response.status_code == 201, response.text
    (row,) = fetch(gh, "SELECT payload FROM directives")
    assert row.payload["text"] == f"About logo.png on branch {work_branch(TASK)} (PR #1): Why?"


def test_a_question_without_a_path_is_about_the_whole_pull_request(
    client: TestClient, gh: Settings
) -> None:
    add_assignment(gh, "s1", claimed_ago=timedelta(hours=1), assignment_id="a1")

    response = client.post(f"{URL}/consult", json={"question": "Why two commits?"})

    assert response.status_code == 201, response.text
    (row,) = fetch(gh, "SELECT payload FROM directives")
    assert row.payload["text"] == (
        f"About the pull request (PR #1) on branch {work_branch(TASK)}: Why two commits?"
    )
    assert "review.consult" in audit_actions(gh)


@pytest.mark.parametrize(
    "body",
    [
        {"line": 3, "question": "Why?"},
        {"path": None, "line": 3, "question": "Why?"},
        {"question": "x" * 4001},
        {"question": ""},
    ],
    ids=["line-without-path", "null-path-with-line", "too-long", "empty"],
)
def test_a_whole_pull_request_question_is_bounded_and_names_no_line(
    client: TestClient, gh: Settings, body: dict[str, Any]
) -> None:
    add_assignment(gh, "s1", claimed_ago=timedelta(hours=1), assignment_id="a1")

    response = client.post(f"{URL}/consult", json=body)

    assert response.status_code == 422
    assert fetch(gh, "SELECT count(*) FROM directives")[0][0] == 0


def test_a_question_without_a_session_is_409(client: TestClient, gh: Settings) -> None:
    response = client.post(f"{URL}/consult", json={"path": "src/app.py", "question": "Why?"})

    assert response.status_code == 409
    assert fetch(gh, "SELECT count(*) FROM directives")[0][0] == 0


# --- who may do it, and the record -------------------------------------------------------


def test_every_route_needs_the_panel_login(client: TestClient) -> None:
    created = draft(client)
    token = enroll_machine(client)
    client.cookies.clear()
    comment_url = f"{URL}/comments/{created['comment_id']}"
    new_draft = {"path": "src/app.py", "line": 11, "side": "RIGHT", "body": "x"}
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", URL, None),
        ("POST", f"{URL}/comments", new_draft),
        ("PATCH", comment_url, {"body": "x"}),
        ("DELETE", comment_url, None),
        ("POST", f"{URL}/submit", {**SHOWN, "event": "APPROVE"}),
        ("POST", f"{URL}/consult", {"path": "src/app.py", "question": "x"}),
        ("POST", f"{URL}/model-run", None),
        ("GET", f"{URL}/activity", None),
    ]

    for method, path, body in calls:
        assert client.request(method, path, json=body).status_code == 401, (method, path)
        machine = {"Authorization": f"Bearer {token}"}
        refused = client.request(method, path, json=body, headers=machine)
        assert refused.status_code == 401, (method, path)


def test_a_cross_origin_submit_is_refused_and_sends_nothing(
    client: TestClient, fake: FakeGitHub
) -> None:
    draft(client)

    response = client.post(
        f"{URL}/submit",
        json={**SHOWN, "event": "COMMENT"},
        headers={"Origin": "http://evil.example"},
    )

    assert response.status_code == 403
    assert fake.repo(SLUG).reviews == []


def test_every_write_is_audited(client: TestClient, gh: Settings) -> None:
    add_assignment(gh, "s1", claimed_ago=timedelta(hours=1), assignment_id="a1")
    created = draft(client)
    client.patch(f"{URL}/comments/{created['comment_id']}", json={"body": "Better."})
    second = draft(client, 12)
    client.delete(f"{URL}/comments/{second['comment_id']}")
    client.post(f"{URL}/submit", json={**SHOWN, "event": "COMMENT"})
    client.post(f"{URL}/consult", json={"path": "src/app.py", "question": "Why?"})

    review_actions = [a for a in audit_actions(gh) if a.startswith("review.")]

    assert review_actions == [
        "review.comment",
        "review.comment",
        "review.comment",
        "review.comment",
        "review.submit",
        "review.consult",
    ]


# --- merging ---------------------------------------------------------------------------


def test_an_approved_pull_request_is_merged_and_the_task_is_done(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    assert client.get(URL).json()["merge"]["available"] is False
    assert client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"}).status_code == 200
    assert client.get(URL).json()["merge"] == {"available": True, "reason": None}

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert response.status_code == 204, response.text
    assert pull.merged is True
    merges = [r for r in fake.api_requests() if r.method == "PUT"]
    assert [r.body for r in merges] == [{"sha": HEAD}]
    task = get_task(gh)
    assert (task.status, get_pull(gh).state) == ("done", "merged")
    assert "review.merge" in audit_actions(gh)


@pytest.mark.parametrize("event", ["COMMENT", "REQUEST_CHANGES"])
def test_a_pull_request_without_an_approval_is_not_merged(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull, event: str
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    client.post(
        f"{URL}/submit",
        json={**SHOWN, "event": event, "body": "Wait."},
    )

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert (response.status_code, response.json()["code"]) == (409, "not_mergeable")
    assert pull.merged is False
    assert get_task(gh).status == "review"


def test_an_approval_of_an_older_head_does_not_merge(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    pull.head_sha = NEW_HEAD

    page = client.get(URL).json()["merge"]
    response = client.post(f"{URL}/merge", json=SHOWN_NEW)

    assert page["available"] is False
    assert (response.status_code, response.json()["detail"]) == (409, page["reason"])
    assert pull.merged is False


def test_a_push_after_the_page_was_read_stops_the_merge(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    """Even one that was approved meanwhile, in another tab."""
    pull.head_sha = NEW_HEAD
    client.post(f"{URL}/submit", json={**SHOWN_NEW, "event": "APPROVE"})

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert (response.status_code, response.json()["code"]) == (409, "head_moved")
    assert pull.merged is False
    assert get_task(gh).status == "review"


def test_a_pull_request_sent_to_another_branch_after_the_page_was_read_takes_no_verdict(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    """The head is the same and the diff is not: it is against another branch."""
    shown = client.get(URL).json()["pr"]
    pull.base = "release"

    verdict = {k: shown[k] for k in ("head_sha", "base_branch")}
    response = client.post(f"{URL}/submit", json={**verdict, "event": "APPROVE"})

    assert (response.status_code, response.json()["code"]) == (409, "base_moved")
    assert fake.repo(SLUG).reviews == []
    assert review_rows(gh) == []


def test_an_approval_for_one_base_branch_does_not_merge_into_another(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    pull.base = "release"

    old_page = client.post(f"{URL}/merge", json=SHOWN)
    offered = client.get(URL).json()["merge"]
    new_page = client.post(f"{URL}/merge", json={"base_branch": "release", "head_sha": HEAD})

    assert (old_page.status_code, old_page.json()["code"]) == (409, "base_moved")
    assert offered["available"] is False
    assert "base branch" in offered["reason"]
    assert (new_page.status_code, new_page.json()["detail"]) == (409, offered["reason"])
    assert pull.merged is False


def test_an_approval_from_before_base_branches_were_kept_does_not_merge(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    fetch(gh, "UPDATE code_reviews SET base_branch = NULL RETURNING 1")

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert (response.status_code, response.json()["code"]) == (409, "not_mergeable")
    assert pull.merged is False


def test_a_merge_keeps_githubs_clock(client: TestClient, gh: Settings) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})

    assert client.post(f"{URL}/merge", json=SHOWN).status_code == 204

    row = get_pull(gh)
    merged_at = datetime.fromisoformat(MERGED_AT)
    assert (row.merged_at, row.closed_at, row.updated_at) == (merged_at, merged_at, merged_at)


def test_a_merge_counts_when_github_does_not_answer_afterwards(
    client: TestClient, gh: Settings, fake: FakeGitHub, pull: FakePull
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    fake.scripted.extend(
        [
            (200, pull_json(pull), {}),
            (200, {"merged": True, "message": "Merged", "sha": "f" * 40}, {}),
            (502, {}, {}),
        ]
    )

    assert client.post(f"{URL}/merge", json=SHOWN).status_code == 204

    assert (get_task(gh).status, get_pull(gh).state) == ("done", "merged")


def test_viewing_a_merged_pull_request_moves_the_task_to_done(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    pull.merged = True

    page = client.get(URL).json()

    assert page["merge"]["available"] is False
    assert get_task(gh).status == "done"


def test_a_draft_pull_request_is_not_merged(client: TestClient, pull: FakePull) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    pull.draft = True

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert (response.status_code, response.json()["code"]) == (409, "not_mergeable")
    assert response.json()["detail"] == client.get(URL).json()["merge"]["reason"]
    assert pull.merged is False


def test_an_approved_pull_request_waits_for_its_task_to_be_in_review(
    client: TestClient, gh: Settings, pull: FakePull
) -> None:
    client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})
    fetch(gh, "UPDATE tasks SET status = 'in_progress' RETURNING 1")

    response = client.post(f"{URL}/merge", json=SHOWN)

    assert (response.status_code, response.json()["detail"]) == (409, "the task is not in review")
    assert pull.merged is False


def test_a_pull_request_of_an_unknown_repository_says_so(
    gh: Settings, fake: FakeGitHub, client: TestClient
) -> None:
    add_pull(gh, "stray", repo="unknown/t9", number=5, state="closed", url="")
    fake.requests.clear()

    for method, path, body in (
        ("GET", "", None),
        ("POST", "/submit", {**SHOWN, "event": "APPROVE"}),
        ("POST", "/merge", SHOWN),
    ):
        response = client.request(method, f"/api/pulls/stray/review{path}", json=body)
        assert (response.status_code, response.json()["code"]) == (409, "repository_unknown")
    assert fake.requests == []


def test_a_name_github_gave_to_another_repository_is_not_reviewed(
    client: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    fetch(
        gh,
        "INSERT INTO github_repos (repo, github_id, installed) "
        "VALUES ('github.com/acme/widgets', 999, true) RETURNING 1",
    )

    response = client.post(f"{URL}/submit", json={**SHOWN, "event": "APPROVE"})

    assert response.status_code == 502
    assert "another repository" in response.json()["detail"]
    assert fake.repo(SLUG).reviews == []


# --- a pull request without a task ----------------------------------------------------------


@pytest.fixture
def by_hand(gh: Settings, fake: FakeGitHub) -> Iterator[TestClient]:
    """The panel with a pull request somebody opened by hand, from a branch of
    any name, in a repository without a project."""
    pull = open_pull(fake)
    pull.head = "fix/Greeting"
    add_pull(gh, head_branch="fix/Greeting")
    with panel(gh, fake) as client:
        yield client


def test_a_pull_request_without_a_task_is_read_commented_approved_and_merged(
    by_hand: TestClient, gh: Settings, fake: FakeGitHub
) -> None:
    page = by_hand.get(URL).json()
    assert (page["pr"]["task_id"], page["pr"]["head_branch"]) == (None, "fix/Greeting")
    assert [f["path"] for f in page["files"]] == ["src/app.py", "logo.png"]

    draft(by_hand, 12, body="Print once.")
    assert by_hand.post(f"{URL}/merge", json=SHOWN).status_code == 409  # not approved yet
    submitted = by_hand.post(
        f"{URL}/submit",
        json={**SHOWN, "event": "APPROVE", "body": "Good."},
    )
    assert submitted.status_code == 200, submitted.text
    assert by_hand.get(URL).json()["merge"] == {"available": True, "reason": None}
    merged = by_hand.post(f"{URL}/merge", json=SHOWN)

    assert merged.status_code == 204, merged.text
    (sent,) = fake.repo(SLUG).reviews
    assert (sent["event"], [c["body"] for c in sent["comments"]]) == ("APPROVE", ["Print once."])
    assert fake.repo(SLUG).pulls[0].merged is True
    assert by_hand.get(URL).json()["pr"]["state"] == "merged"
    assert get_pull(gh).merged_at is not None


def test_a_pull_request_without_a_task_has_nobody_to_ask(by_hand: TestClient, gh: Settings) -> None:
    assert by_hand.get(URL).json()["consult_session_id"] is None

    response = by_hand.post(f"{URL}/consult", json={"question": "Why?"})

    assert response.status_code == 409
    assert fetch(gh, "SELECT count(*) FROM directives")[0][0] == 0
