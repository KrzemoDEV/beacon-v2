"""Projects, their repositories, and how sessions are mapped to them."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, projects
from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.db import create_engine
from beacon.domain.status import SessionStatus
from beacon.domain.tasks import TaskStatus
from beacon.errors import Invalid
from beacon.models import KbPage, Project, Task
from tests.board_helpers import add_project, add_session, create, run_db, task_row
from tests.conftest import live_stream, post_event
from tests.ledger_helpers import REMOTE, body, login, s_headers, world

TOKEN_URL = "https://user:tok_SECRET@github.com/Example/Demo.git"


def _create(client: TestClient, slug: str = "demo", **extra: Any) -> dict[str, Any]:
    response = client.post("/api/projects", json={"slug": slug, "name": slug.title(), **extra})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _session(client: TestClient, session_id: str = "session-1") -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"/api/sessions/{session_id}").json()
    return body


def test_project_routes_need_login(client: TestClient) -> None:
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/projects", json={"slug": "x", "name": "X"}).status_code == 401
    assert client.get("/api/repos/unassigned").status_code == 401


def test_create_list_get_and_patch(user_client: TestClient) -> None:
    # kb_path is checked against the KB, so its own tests are in test_kb_api.
    _create(user_client)
    assert (
        user_client.post("/api/projects", json={"slug": "demo", "name": "Again"}).status_code == 409
    )

    listed = user_client.get("/api/projects").json()
    assert [p["slug"] for p in listed] == ["demo"]

    patched = user_client.patch("/api/projects/demo", json={"name": "Renamed"}).json()
    assert (patched["name"], patched["kb_path"]) == ("Renamed", None)
    cleared = user_client.patch("/api/projects/demo", json={"kb_path": None}).json()
    assert cleared["kb_path"] is None
    assert user_client.get("/api/projects/nope").status_code == 404


# "demo\n": a `$`-anchored pattern accepts one trailing newline.
@pytest.mark.parametrize("slug", ["Demo", "-demo", "de mo", "a" * 64, "", "demo\n"])
def test_bad_slugs_are_refused(user_client: TestClient, slug: str) -> None:
    response = user_client.post("/api/projects", json={"slug": slug, "name": "X"})
    assert response.status_code == 400


def test_a_kb_path_with_a_trailing_newline_is_refused_by_the_service(settings: Settings) -> None:
    """The route normalises the path first; the service's own check must
    hold for any other caller."""

    async def go(db: AsyncSession) -> None:
        await projects.create_project(
            db, OWNER, slug="demo", name="Demo", kb_path="projects/demo\n"
        )

    with pytest.raises(Invalid, match="kb_path"):
        run_db(settings, go)


@pytest.mark.parametrize("kb_path", ["../etc", "projects/demo"])
def test_kb_paths_need_the_kb_link(user_client: TestClient, kb_path: str) -> None:
    """With the KB link off, no kb_path can be set (409), whatever it is."""
    response = user_client.post(
        "/api/projects", json={"slug": "demo", "name": "Demo", "kb_path": kb_path}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "kb_off"
    assert "KB integration is off" in response.json()["detail"]


def test_an_unknown_repo_is_listed_without_its_credentials(user_client: TestClient) -> None:
    post_event(user_client, git_remote=TOKEN_URL, git_branch="main", git_head="abc1234")

    unassigned = user_client.get("/api/repos/unassigned").json()
    assert unassigned == [
        {
            "git_remote": "github.com/example/demo",
            "event_count": 1,
            "last_seen_at": unassigned[0]["last_seen_at"],
            "example_cwd": "/home/dev/beacon",
        }
    ]
    # No project owns the repo, so the session was not kept.
    assert user_client.get("/api/sessions/session-1").status_code == 404


def test_adding_a_repo_backfills_and_later_events_keep_the_project(
    user_client: TestClient,
) -> None:
    project = _create(user_client)
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    post_event(user_client, git_remote=TOKEN_URL, git_branch="main", git_head="abc1234")
    session = _session(user_client)
    assert session["git_remote"] == "github.com/example/demo"
    assert (session["git_branch"], session["git_head"]) == ("main", "abc1234")
    assert session["project_id"] == project["project_id"]

    # The repo is let go and the session, which keeps reporting, belongs to no
    # project; adding the repo again takes it back in.
    user_client.delete("/api/projects/demo/repos", params={"remote": "github.com/example/demo"})
    post_event(user_client, git_remote=TOKEN_URL)
    assert _session(user_client)["project_id"] is None

    added = user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL}).json()
    assert added["repos"] == ["github.com/example/demo"]
    assert added["session_count"] == 1
    assert _session(user_client)["project_id"] == project["project_id"]
    assert user_client.get("/api/repos/unassigned").json() == []

    # An event without git info (an older reporter) keeps both the remote
    # and the project.
    post_event(user_client, git_remote=None)
    session = _session(user_client)
    assert session["project_id"] == project["project_id"]
    assert session["git_remote"] == "github.com/example/demo"

    # A brand-new session from the same repo is mapped on its first event.
    post_event(user_client, session_id="session-2", git_remote="git@github.com:example/demo.git")
    assert _session(user_client, "session-2")["project_id"] == project["project_id"]


def test_a_repo_belongs_to_one_project(user_client: TestClient) -> None:
    _create(user_client, "one")
    _create(user_client, "two")
    url = "git@github.com:example/demo.git"
    assert user_client.post("/api/projects/one/repos", json={"remote_url": url}).status_code == 200
    # Same project again: idempotent.
    assert user_client.post("/api/projects/one/repos", json={"remote_url": url}).status_code == 200
    response = user_client.post("/api/projects/two/repos", json={"remote_url": url})
    assert response.status_code == 409
    assert response.json()["code"] == "repo_taken"
    assert "another project" in response.json()["detail"]


def test_removing_a_repo_clears_its_sessions(user_client: TestClient) -> None:
    _create(user_client)
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    post_event(user_client, git_remote=TOKEN_URL)

    response = user_client.delete(
        "/api/projects/demo/repos", params={"remote": "github.com/example/demo"}
    )
    assert response.status_code == 200
    assert response.json()["repos"] == []
    assert _session(user_client)["project_id"] is None

    # The repo is offered right away, with what its session had sent so far.
    offered = user_client.get("/api/repos/unassigned").json()
    assert [(r["git_remote"], r["event_count"]) for r in offered] == [
        ("github.com/example/demo", 1)
    ]

    # The session goes on reporting from a repo no project owns: the same row counts on.
    post_event(user_client, git_remote=TOKEN_URL)
    assert [r["event_count"] for r in user_client.get("/api/repos/unassigned").json()] == [2]


def test_archive_unarchive_and_typed_confirm_delete(user_client: TestClient) -> None:
    _create(user_client)
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    post_event(user_client, git_remote=TOKEN_URL)

    assert user_client.post("/api/projects/demo/archive").json()["archived_at"] is not None
    assert user_client.post("/api/projects/demo/unarchive").json()["archived_at"] is None

    assert user_client.delete("/api/projects/demo").status_code == 400
    assert user_client.delete("/api/projects/demo", params={"confirm": "other"}).status_code == 400
    assert user_client.delete("/api/projects/demo", params={"confirm": "demo"}).status_code == 204
    assert user_client.get("/api/projects").json() == []
    # The session outlives its project.
    assert _session(user_client)["project_id"] is None


def test_a_delete_tells_open_panels_about_the_sessions_it_unlinks(user_client: TestClient) -> None:
    _create(user_client)
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    post_event(user_client, git_remote=TOKEN_URL)

    with live_stream(user_client) as next_message:
        response = user_client.delete("/api/projects/demo", params={"confirm": "demo"})
        assert response.status_code == 204
        while (message := next_message())["type"] != "session":
            pass

    assert (message["session"]["session_id"], message["session"]["project_id"]) == (
        "session-1",
        None,
    )


@pytest.mark.parametrize(
    "status",
    [TaskStatus.QUEUED, TaskStatus.BLOCKED, TaskStatus.REVIEW, TaskStatus.FAILED],
)
def test_a_project_with_unfinished_tasks_is_not_deleted(
    user_client: TestClient, settings: Settings, status: TaskStatus
) -> None:
    """Its tasks would lose their project and with it the only thing that
    keeps them from being assigned to a session of any other project."""
    project_id = _create(user_client)["project_id"]
    task_id = create(settings, project_id=project_id)
    _set_task_status(settings, task_id, status)

    response = user_client.delete("/api/projects/demo", params={"confirm": "demo"})

    assert response.status_code == 409
    assert response.json()["code"] == "project_has_open_tasks"
    assert user_client.get("/api/projects/demo").status_code == 200
    assert task_row(settings, task_id).project_id == project_id


@pytest.mark.parametrize("status", [TaskStatus.DONE, TaskStatus.CANCELLED])
def test_finished_tasks_do_not_hold_a_delete_back(
    user_client: TestClient, settings: Settings, status: TaskStatus
) -> None:
    project_id = _create(user_client)["project_id"]
    task_id = create(settings, project_id=project_id)
    _set_task_status(settings, task_id, status)

    response = user_client.delete("/api/projects/demo", params={"confirm": "demo"})

    assert response.status_code == 204
    # The task outlives its project, in none, as finished as it was.
    assert (task_row(settings, task_id).project_id, task_row(settings, task_id).status) == (
        None,
        status,
    )


def test_project_writes_are_audited_as_the_logged_in_human(user_client: TestClient) -> None:
    # A body claiming another actor changes nothing: the principal comes
    # from the credential, never from the payload.
    user_client.post(
        "/api/projects", json={"slug": "demo", "name": "Demo", "actor": "orchestrator"}
    )
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})

    rows = user_client.get("/api/audit").json()
    assert [(r["action"], r["actor_kind"], r["actor_id"]) for r in rows[:2]] == [
        ("project.repo_add", "human", "owner"),
        ("project.create", "human", "owner"),
    ]


@pytest.fixture
def listener_calls() -> Iterator[list[str]]:
    """Register a lifecycle listener for one test, then remove it."""
    calls: list[str] = []

    async def record(db: AsyncSession, project: Project) -> None:
        calls.append(project.slug)
        if project.slug == "boom":
            raise RuntimeError("listener failed")

    projects.on_created(record)
    yield calls
    projects._listeners["created"].remove(record)


def test_a_failing_listener_rolls_the_create_back(
    user_client: TestClient, listener_calls: list[str]
) -> None:
    _create(user_client, "fine")
    with pytest.raises(RuntimeError):
        user_client.post("/api/projects", json={"slug": "boom", "name": "Boom"})

    assert listener_calls == ["fine", "boom"]
    assert [p["slug"] for p in user_client.get("/api/projects").json()] == ["fine"]


def test_re_adding_a_repo_repairs_an_unassigned_session(
    user_client: TestClient, settings: Any
) -> None:
    project = _create(user_client)
    user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    post_event(user_client, git_remote=TOKEN_URL)

    # A session left unassigned (e.g. by a race between ingest and add_repo).
    async def unassign() -> None:
        engine = create_engine(settings.database_url)
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE sessions SET project_id = NULL"))
        await engine.dispose()

    asyncio.run(unassign())
    assert _session(user_client)["project_id"] is None

    again = user_client.post("/api/projects/demo/repos", json={"remote_url": TOKEN_URL})
    assert again.status_code in (200, 201)
    assert _session(user_client)["project_id"] == project["project_id"]


def test_a_project_starts_on_the_server_default_threshold(user_client: TestClient) -> None:
    created = _create(user_client)

    assert created["stale_after_seconds"] is None
    assert user_client.get("/api/health").json()["stale_after_seconds"] == 900


def test_the_threshold_is_set_kept_and_cleared(user_client: TestClient) -> None:
    _create(user_client)

    set_ = user_client.patch("/api/projects/demo", json={"stale_after_seconds": 300})
    renamed = user_client.patch("/api/projects/demo", json={"name": "Renamed"})
    listed = user_client.get("/api/projects").json()
    cleared = user_client.patch("/api/projects/demo", json={"stale_after_seconds": None})

    assert (set_.status_code, set_.json()["stale_after_seconds"]) == (200, 300)
    # Leaving the field out keeps the value.
    assert renamed.json()["stale_after_seconds"] == 300
    assert [p["stale_after_seconds"] for p in listed] == [300]
    assert (cleared.status_code, cleared.json()["stale_after_seconds"]) == (200, None)


def test_threshold_changes_are_audited(user_client: TestClient) -> None:
    _create(user_client)

    user_client.patch("/api/projects/demo", json={"stale_after_seconds": 300})
    user_client.patch("/api/projects/demo", json={"stale_after_seconds": 300})  # no change
    user_client.patch("/api/projects/demo", json={"stale_after_seconds": None})

    rows = user_client.get("/api/audit").json()
    updates = [
        (r["actor_kind"], r["payload_digest"]) for r in rows if r["action"] == "project.update"
    ]
    # Newest first; the log keeps a digest of what changed, not the value.
    assert updates == [
        ("human", audit.digest({"stale_after_seconds": None})),
        ("human", audit.digest({"stale_after_seconds": 300})),
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (60, 200),
        (604_800, 200),
        (59, 422),
        (604_801, 422),
        (0, 422),
        (-900, 422),
        (1.5, 422),
        ("fast", 422),
        ([900], 422),
    ],
    ids=["min", "max", "below-min", "above-max", "zero", "negative", "fraction", "text", "list"],
)
def test_the_threshold_is_bounded(user_client: TestClient, value: object, expected: int) -> None:
    _create(user_client)

    response = user_client.patch("/api/projects/demo", json={"stale_after_seconds": value})

    assert response.status_code == expected
    if expected == 422:
        assert user_client.get("/api/projects/demo").json()["stale_after_seconds"] is None


def test_the_database_refuses_an_out_of_range_threshold(settings: Settings) -> None:
    with pytest.raises(IntegrityError, match="ck_projects_stale_after_range"):
        add_project(settings, stale_after_seconds=59)


# --- review guidelines --------------------------------------------------------------


def test_review_guidelines_are_set_kept_and_cleared(user_client: TestClient) -> None:
    created = _create(user_client)
    guidelines = "Check error handling.\nNo secrets in logs."

    set_ = user_client.patch("/api/projects/demo", json={"review_guidelines": guidelines})
    renamed = user_client.patch("/api/projects/demo", json={"name": "Renamed"})
    got = user_client.get("/api/projects/demo").json()
    listed = user_client.get("/api/projects").json()
    cleared = user_client.patch("/api/projects/demo", json={"review_guidelines": None})

    # None means Beacon's built-in guidelines.
    assert created["review_guidelines"] is None
    assert (set_.status_code, set_.json()["review_guidelines"]) == (200, guidelines)
    # Leaving the field out keeps the value.
    assert renamed.json()["review_guidelines"] == guidelines
    assert got["review_guidelines"] == guidelines
    assert [p["review_guidelines"] for p in listed] == [guidelines]
    assert (cleared.status_code, cleared.json()["review_guidelines"]) == (200, None)


def test_blank_review_guidelines_clear_them(user_client: TestClient) -> None:
    _create(user_client)
    user_client.patch("/api/projects/demo", json={"review_guidelines": "Check the tests."})

    blank = user_client.patch("/api/projects/demo", json={"review_guidelines": " \n "})

    assert (blank.status_code, blank.json()["review_guidelines"]) == (200, None)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("g" * 20_000, 200), ("g" * 20_001, 422), ("nul\x00byte", 422), (["a list"], 422)],
    ids=["max", "above-max", "nul", "list"],
)
def test_review_guidelines_are_bounded(
    user_client: TestClient, value: object, expected: int
) -> None:
    _create(user_client)

    response = user_client.patch("/api/projects/demo", json={"review_guidelines": value})

    assert response.status_code == expected
    stored = user_client.get("/api/projects/demo").json()["review_guidelines"]
    assert stored == (value if expected == 200 else None)


def test_review_guideline_changes_are_audited(user_client: TestClient) -> None:
    _create(user_client)

    user_client.patch("/api/projects/demo", json={"review_guidelines": "Check the tests."})
    user_client.patch("/api/projects/demo", json={"review_guidelines": "Check the tests."})  # same
    user_client.patch("/api/projects/demo", json={"review_guidelines": None})

    rows = user_client.get("/api/audit").json()
    updates = [
        (r["actor_kind"], r["payload_digest"]) for r in rows if r["action"] == "project.update"
    ]
    # Newest first; the log keeps a digest of what changed, not the text.
    assert updates == [
        ("human", audit.digest({"review_guidelines": None})),
        ("human", audit.digest({"review_guidelines": "Check the tests."})),
    ]


def test_review_guidelines_need_the_login(client: TestClient) -> None:
    response = client.patch("/api/projects/demo", json={"review_guidelines": "x"})

    assert response.status_code == 401


# --- counts on every project ---------------------------------------------------------

ALL_STATUSES = {"idle", "working", "ready", "waiting", "error", "done"}


def _set_task_status(settings: Settings, task_id: str, status: TaskStatus) -> None:
    async def go(db: AsyncSession) -> None:
        await db.execute(update(Task).where(Task.task_id == task_id).values(status=status))

    run_db(settings, go)


def _add_kb_page(
    settings: Settings,
    project_id: str | None,
    path: str,
    *,
    shared: bool,
    deleted: bool = False,
) -> None:
    at = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    async def go(db: AsyncSession) -> None:
        db.add(
            KbPage(
                path=path,
                project_id=project_id,
                last_modified=1,
                size=1,
                seen_at=at,
                shared_body="Shared text." if shared else None,
                deleted_at=at if deleted else None,
            )
        )

    run_db(settings, go)


def _propose(client: TestClient, token: str, subject: str) -> dict[str, Any]:
    response = client.post(
        "/api/projects/demo/ledger/entries",
        json=body(type="decision", subject=subject, status="accepted", summary=f"Use {subject}"),
        headers=s_headers(token),
    )
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    return entry


def test_a_project_with_nothing_in_it_counts_zero(user_client: TestClient) -> None:
    created = _create(user_client)

    for project in (created, user_client.get("/api/projects/demo").json()):
        assert project["sessions_by_status"] == dict.fromkeys(ALL_STATUSES, 0)
        assert project["session_count"] == 0
        assert (project["open_tasks"], project["pending_proposals"], project["kb_shared"]) == (
            0,
            0,
            0,
        )
        assert project["oldest_pending_at"] is None
    assert user_client.get("/api/projects").json()[0]["sessions_by_status"] == dict.fromkeys(
        ALL_STATUSES, 0
    )


def test_sessions_are_counted_by_status_done_included(
    user_client: TestClient, settings: Settings
) -> None:
    project_id = _create(user_client)["project_id"]
    _create(user_client, "other")
    for name, status in [
        ("a", SessionStatus.WORKING),
        ("b", SessionStatus.WORKING),
        ("c", SessionStatus.DONE),
        ("d", SessionStatus.ERROR),
    ]:
        add_session(settings, name, status=status, project_id=project_id)
    add_session(settings, "elsewhere", status=SessionStatus.WAITING)  # no project

    expected = {"idle": 0, "working": 2, "ready": 0, "waiting": 0, "error": 1, "done": 1}
    listed = {p["slug"]: p for p in user_client.get("/api/projects").json()}
    assert listed["demo"]["sessions_by_status"] == expected
    assert listed["demo"]["session_count"] == 4
    assert listed["other"]["sessions_by_status"] == dict.fromkeys(ALL_STATUSES, 0)
    assert user_client.get("/api/projects/demo").json()["sessions_by_status"] == expected


def test_open_tasks_leave_out_done_and_cancelled(
    user_client: TestClient, settings: Settings
) -> None:
    project_id = _create(user_client)["project_id"]
    other = _create(user_client, "other")["project_id"]
    for status in (
        TaskStatus.QUEUED,
        TaskStatus.REVIEW,
        TaskStatus.FAILED,
        TaskStatus.DONE,
        TaskStatus.CANCELLED,
    ):
        _set_task_status(settings, create(settings, project_id=project_id), status)
    create(settings, project_id=other)
    create(settings)  # on no project

    listed = {p["slug"]: p["open_tasks"] for p in user_client.get("/api/projects").json()}
    assert listed == {"demo": 3, "other": 1}
    assert user_client.get("/api/projects/demo").json()["open_tasks"] == 3


def test_pending_proposals_follow_the_review_queue(client: TestClient) -> None:
    token = world(client)
    first = _propose(client, token, "api/ttl")
    _propose(client, token, "api/retries")
    login(client)

    project = client.get("/api/projects").json()[0]
    assert project["pending_proposals"] == 2
    # The oldest waiting proposal, the same time the review queue shows.
    assert project["oldest_pending_at"] == first["provenance"]["time"]
    assert len(client.get("/api/ledger/review").json()) == 2
    assert client.get("/api/ledger/health").json()["pending_reviews"] == 2

    assert client.post(
        f"/api/projects/demo/ledger/entries/{first['id']}/accept", json={}
    ).is_success
    after = client.get("/api/projects/demo").json()
    assert after["pending_proposals"] == 1
    assert after["oldest_pending_at"] is not None
    assert after["oldest_pending_at"] > first["provenance"]["time"]


def test_an_archived_project_has_no_pending_proposals(client: TestClient) -> None:
    token = world(client)
    _propose(client, token, "api/ttl")
    login(client)
    assert client.get("/api/projects/demo").json()["pending_proposals"] == 1

    archived = client.post("/api/projects/demo/archive").json()

    # Like the review queue: an archived ledger is read-only, nobody waits on it.
    assert (archived["pending_proposals"], archived["oldest_pending_at"]) == (0, None)
    assert client.get("/api/ledger/review").json() == []
    assert client.get("/api/projects").json()[0]["pending_proposals"] == 0
    # The other counts do not change with archiving.
    assert archived["session_count"] == 1


def test_kb_shared_counts_live_shared_pages_of_the_project(
    user_client: TestClient, settings: Settings
) -> None:
    project_id = _create(user_client, kb_path=None)["project_id"]
    other = _create(user_client, "other")["project_id"]
    _create(user_client, "no-kb")
    _add_kb_page(settings, project_id, "demo/a", shared=True)
    _add_kb_page(settings, project_id, "demo/b", shared=True)
    _add_kb_page(settings, project_id, "demo/private", shared=False)
    _add_kb_page(settings, project_id, "demo/gone", shared=True, deleted=True)
    _add_kb_page(settings, other, "other/a", shared=True)
    _add_kb_page(settings, None, "unowned/a", shared=True)

    listed = {p["slug"]: p["kb_shared"] for p in user_client.get("/api/projects").json()}
    # A project without a KB, and one whose pages are all private, count 0.
    assert listed == {"demo": 2, "no-kb": 0, "other": 1}
    # The Knowledge tab's tile says the same.
    tile = user_client.get("/api/projects/demo/knowledge/inventory").json()["kb_pages"]
    assert tile["shared"] == 2
    assert user_client.get("/api/projects/demo").json()["kb_shared"] == 2


def test_the_list_runs_a_fixed_number_of_queries(
    user_client: TestClient, settings: Settings
) -> None:
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    engine = user_client.app.state.engine.sync_engine  # type: ignore[attr-defined]
    event.listen(engine, "before_cursor_execute", record)

    def queries_for_list() -> int:
        statements.clear()
        assert user_client.get("/api/projects").status_code == 200
        return len(statements)

    def fill(slug: str) -> None:
        project_id = _create(user_client, slug)["project_id"]
        add_session(settings, f"s-{slug}", project_id=project_id)
        _set_task_status(settings, create(settings, project_id=project_id), TaskStatus.REVIEW)
        _add_kb_page(settings, project_id, f"{slug}/page", shared=True)
        user_client.post(f"/api/projects/{slug}/repos", json={"remote_url": f"github.com/x/{slug}"})

    try:
        fill("p1")
        one = queries_for_list()
        for n in range(2, 6):
            fill(f"p{n}")
        five = queries_for_list()
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert len(user_client.get("/api/projects").json()) == 5
    assert one == five


# --- create in one request -----------------------------------------------------------


def _slugs(client: TestClient) -> list[str]:
    return [p["slug"] for p in client.get("/api/projects").json()]


def test_create_takes_repos_guidelines_and_threshold(user_client: TestClient) -> None:
    created = _create(
        user_client,
        repos=["git@github.com:example/api.git", TOKEN_URL],
        review_guidelines="Flag missing tests.",
        stale_after_seconds=900,
    )

    assert created["repos"] == ["github.com/example/api", "github.com/example/demo"]
    assert created["review_guidelines"] == "Flag missing tests."
    assert created["stale_after_seconds"] == 900
    assert user_client.get("/api/projects/demo").json() == created
    assert user_client.get("/api/repos/unassigned").json() == []
    actions = [r["action"] for r in user_client.get("/api/audit").json()]
    assert actions.count("project.repo_add") == 2


def test_create_without_the_new_fields_is_unchanged(user_client: TestClient) -> None:
    created = _create(user_client)

    assert (created["repos"], created["review_guidelines"], created["stale_after_seconds"]) == (
        [],
        None,
        None,
    )


def test_a_taken_repo_refuses_the_whole_create(user_client: TestClient) -> None:
    _create(user_client, "one", repos=["github.com/example/api"])

    response = user_client.post(
        "/api/projects",
        json={
            "slug": "two",
            "name": "Two",
            "repos": ["github.com/example/free", "github.com/example/api"],
            "review_guidelines": "Be strict.",
            "stale_after_seconds": 900,
        },
    )

    assert response.status_code == 409
    assert response.json()["code"] == "repo_taken"
    # Nothing of it was kept: no project, and the free repo is not taken.
    assert _slugs(user_client) == ["one"]
    assert user_client.post(
        "/api/projects",
        json={"slug": "three", "name": "Three", "repos": ["github.com/example/free"]},
    ).is_success


def test_a_bad_remote_refuses_the_whole_create(user_client: TestClient) -> None:
    response = user_client.post(
        "/api/projects",
        json={"slug": "demo", "name": "Demo", "repos": ["github.com/example/api", "not a remote"]},
    )

    assert response.status_code == 400
    assert _slugs(user_client) == []
    assert user_client.get("/api/repos/unassigned").json() == []


@pytest.mark.parametrize(
    "extra",
    [
        {"stale_after_seconds": 59},
        {"stale_after_seconds": 604_801},
        {"review_guidelines": "x" * (projects.MAX_REVIEW_GUIDELINES + 1)},
        {"repos": [f"github.com/example/r{n}" for n in range(51)]},
        {"repos": ["github.com/example/" + "r" * 500]},
    ],
    ids=["stale-low", "stale-high", "guidelines-long", "too-many-repos", "long-remote"],
)
def test_out_of_range_create_values_are_refused(
    user_client: TestClient, extra: dict[str, Any]
) -> None:
    response = user_client.post("/api/projects", json={"slug": "demo", "name": "Demo", **extra})

    assert response.status_code == 422
    assert _slugs(user_client) == []


def test_the_create_limits_are_inclusive(user_client: TestClient) -> None:
    created = _create(
        user_client,
        repos=[f"github.com/example/r{n}" for n in range(50)],
        review_guidelines="x" * projects.MAX_REVIEW_GUIDELINES,
        stale_after_seconds=60,
    )

    assert len(created["repos"]) == 50
    assert _create(user_client, "other", stale_after_seconds=604_800)["stale_after_seconds"] == (
        604_800
    )


# --- archived projects ---------------------------------------------------------------


def test_an_archived_project_takes_no_new_repository(user_client: TestClient) -> None:
    _create(user_client, repos=["github.com/example/api"])
    user_client.post("/api/projects/demo/archive")

    response = user_client.post("/api/projects/demo/repos", json={"remote_url": REMOTE})

    assert response.status_code == 409
    assert response.json()["code"] == "project_archived"
    assert user_client.get("/api/projects/demo").json()["repos"] == ["github.com/example/api"]
    # Taking a repository away still works, and unarchiving lets it take one again.
    assert user_client.delete(
        "/api/projects/demo/repos", params={"remote": "github.com/example/api"}
    ).is_success
    user_client.post("/api/projects/demo/unarchive")
    assert user_client.post("/api/projects/demo/repos", json={"remote_url": REMOTE}).is_success
