"""The pull-request sync: the ``github_pr_sync`` poll of every repository the
App sees, and the ``github_pr_link`` job (after a task's ``done`` report),
against the fake GitHub API."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import project_repos
from beacon.auth.principals import OWNER
from beacon.board import branches, deletion
from beacon.config import Settings
from beacon.domain.reviews import PrState, work_branch
from beacon.domain.tasks import TERMINAL_TASK_STATUSES, TaskStatus
from beacon.github import pulls, sync
from beacon.github.client import GitHubClient, GitHubUnavailable
from beacon.models import AuditEntry, Pull, Task
from beacon.worker.registry import handlers, job_context, schedule
from tests.board_helpers import add_project, fetch, in_db, run_db
from tests.fakes.github_server import FakeGitHub, FakePull, github_settings, make_key_pair
from tests.review_helpers import pull_row

REPO = "github.com/acme/widgets"
SLUG = "acme/widgets"


@pytest.fixture
def key_pair() -> tuple[bytes, bytes]:
    return make_key_pair()


@pytest.fixture
def fake(key_pair: tuple[bytes, bytes]) -> FakeGitHub:
    fake = FakeGitHub(public_key=key_pair[1])
    fake.repo(SLUG)
    return fake


@pytest.fixture
def gh(
    settings: Settings,
    fake: FakeGitHub,
    key_pair: tuple[bytes, bytes],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    """GitHub on, against the fake, for the registered jobs too."""
    key_file = tmp_path / "app.pem"
    key_file.write_bytes(key_pair[0])
    on = github_settings(settings, key_file)
    monkeypatch.setattr(sync, "shared", lambda s: GitHubClient(s, transport=fake.transport()))
    return on


def add_task(
    settings: Settings,
    task_id: str = "t1",
    *,
    status: TaskStatus = TaskStatus.REVIEW,
    branch: bool = True,
    result: str | None = "All done.",
    pr_number: int | None = None,
    pr_state: PrState = PrState.OPEN,
    searched_ago: timedelta | None = None,
) -> None:
    """A task, linked to a stored pull request when it has a ``pr_number``."""

    async def go(db: AsyncSession) -> None:
        now = datetime.now(UTC)
        pull_id = None if pr_number is None else f"pull-{pr_number}"
        if pull_id is not None:
            row = pull_row(
                pull_id,
                repo=REPO,
                number=pr_number,
                state=pr_state.value,
                head_branch=work_branch(task_id),
            )
            db.add(row)
            await db.flush()
        db.add(
            Task(
                task_id=task_id,
                title=f"Task {task_id}",
                brief="do it",
                status=status,
                result=result,
                created_at=now,
                updated_at=now,
                created_by_kind="human",
                created_by_id="owner",
                repo=REPO if branch else None,
                base_branch="develop" if branch else None,
                work_branch=work_branch(task_id) if branch else None,
                pull_id=pull_id,
                pull_searched_at=now - searched_ago if searched_ago is not None else None,
            )
        )

    run_db(settings, go)


def get_task(settings: Settings, task_id: str = "t1") -> Task:
    async def go(db: AsyncSession) -> Task:
        task = await db.get(Task, task_id)
        assert task is not None
        return task

    return run_db(settings, go)


def linked_pull(settings: Settings, task_id: str = "t1") -> Pull | None:
    """The pull request the task points at."""

    async def go(db: AsyncSession) -> Pull | None:
        return await db.scalar(
            select(Pull).join(Task, Task.pull_id == Pull.pull_id).where(Task.task_id == task_id)
        )

    return run_db(settings, go)


def linked_number(settings: Settings, task_id: str = "t1") -> int | None:
    pull = linked_pull(settings, task_id)
    return None if pull is None else pull.number


def stored(settings: Settings) -> dict[tuple[str, int], str]:
    """Every pull request Beacon holds: (repository, number) -> state."""

    async def go(db: AsyncSession) -> dict[tuple[str, int], str]:
        return {(pull.repo, pull.number): pull.state for pull in await db.scalars(select(Pull))}

    return run_db(settings, go)


def audit_actions(settings: Settings) -> list[tuple[str, str | None]]:
    async def go(db: AsyncSession) -> list[tuple[str, str | None]]:
        rows = await db.execute(
            select(AuditEntry.action, AuditEntry.target).order_by(AuditEntry.id)
        )
        return [(row.action, row.target) for row in rows]

    return run_db(settings, go)


def link(settings: Settings, payload: dict[str, Any] | None = None) -> None:
    job = payload or {"task_id": "t1"}
    run_db(settings, lambda db: handlers[branches.PR_LINK_JOB](job_context(db, job, settings)))


def poll(settings: Settings) -> None:
    run_db(settings, lambda db: handlers[sync.SYNC_JOB](job_context(db, {}, settings)))


def posts(fake: FakeGitHub) -> list[str]:
    return [r.path for r in fake.api_requests() if r.method == "POST"]


# --- the link job ----------------------------------------------------------------------------


def test_an_existing_pull_is_linked(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh)
    pull = fake.add_pull(SLUG, head="beacon/t1", base="develop", head_sha="a" * 40)

    link(gh)

    linked = linked_pull(gh)
    assert linked is not None
    assert (linked.repo, linked.number, linked.url, linked.state, linked.head_sha) == (
        REPO,
        pull.number,
        f"https://github.com/acme/widgets/pull/{pull.number}",
        "open",
        "a" * 40,
    )
    assert get_task(gh).pull_searched_at is not None
    assert posts(fake) == []
    assert audit_actions(gh) == [("task.pr_linked", "t1")]


def test_a_task_in_review_with_a_pushed_branch_gets_a_pull(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh, result="Fixed it, thanks @octocat and @acme/team. Fixes #12.")
    fake.repo(SLUG).branches.add("beacon/t1")

    link(gh)

    (opened,) = fake.repo(SLUG).pulls
    assert (opened.head, opened.base, opened.title) == ("beacon/t1", "develop", "Task t1")
    assert opened.body == (
        "Beacon task t1\n\nFixed it, thanks @\u200doctocat and @\u200dacme/team. Fixes #\u200d12."
    )
    assert linked_number(gh) == opened.number
    assert audit_actions(gh) == [("task.pr_opened", "t1")]


def test_the_body_of_an_opened_pull_is_capped(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh, result="x" * 10_000)
    fake.repo(SLUG).branches.add("beacon/t1")

    link(gh)

    (opened,) = fake.repo(SLUG).pulls
    assert len(opened.body) == sync.MAX_BODY_CHARS
    assert opened.body.startswith("Beacon task t1\n\nxxx")


def test_a_task_still_in_progress_without_a_pull_is_only_stamped(
    gh: Settings, fake: FakeGitHub
) -> None:
    add_task(gh, status=TaskStatus.IN_PROGRESS)
    fake.repo(SLUG).branches.add("beacon/t1")

    link(gh)

    task = get_task(gh)
    assert task.pull_id is None
    assert task.pull_searched_at is not None
    assert posts(fake) == []
    assert audit_actions(gh) == []


def test_a_task_in_review_without_a_pushed_branch_opens_nothing(
    gh: Settings, fake: FakeGitHub
) -> None:
    add_task(gh)

    link(gh)

    assert fake.repo(SLUG).pulls == []
    assert get_task(gh).pull_id is None


def test_a_task_without_a_branch_is_left_alone(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh, branch=False)

    link(gh)

    assert fake.requests == []
    assert get_task(gh).pull_searched_at is None


def test_a_pull_opened_meanwhile_is_linked_instead(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh)
    pull = fake.add_pull(SLUG, head="beacon/t1")
    # The first search misses it (the agent opened it a moment later).
    fake.scripted.append((200, [], {}))

    link(gh)

    assert len(fake.repo(SLUG).pulls) == 1
    assert linked_number(gh) == pull.number
    assert audit_actions(gh) == [("task.pr_linked", "t1")]


def test_github_down_fails_the_link_job_so_it_is_retried(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh)
    fake.down = True

    with pytest.raises(GitHubUnavailable):
        link(gh)

    task = get_task(gh)
    assert task.pull_id is None
    assert task.pull_searched_at is not None


def test_github_switched_off_links_nothing(
    gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = gh.model_copy(update={"github_enabled": False})
    add_task(gh)
    fake.add_pull(SLUG, head="beacon/t1")

    link(off)
    poll(off)

    assert fake.requests == []
    assert get_task(gh).pull_searched_at is None


def test_an_unknown_task_is_nothing_to_do(gh: Settings, fake: FakeGitHub) -> None:
    link(gh, {"task_id": "nope"})

    assert fake.requests == []


def repositories(fake: FakeGitHub, *slugs: str) -> dict[str, Any]:
    """The installation's list, for a scripted exchange."""
    for slug in slugs:
        fake.repo(slug)
    return {"repositories": [fake.listed(slug) for slug in slugs]}


# --- the poll: every repository ----------------------------------------------------------------


def open_by_hand(fake: FakeGitHub, slug: str = SLUG, **kw: Any) -> FakePull:
    return fake.add_pull(slug, head=kw.pop("head", "fix/anything"), **kw)


def test_the_poll_stores_the_open_pulls_of_every_repository_the_app_sees(
    gh: Settings, fake: FakeGitHub
) -> None:
    mine = open_by_hand(fake, title="Fix it", author="alice", draft=True)
    other = open_by_hand(fake, "Acme/Gadgets")
    open_by_hand(fake, state="closed")

    poll(gh)

    assert stored(gh) == {
        (REPO, mine.number): "open",
        ("github.com/acme/gadgets", other.number): "open",
    }
    rows = run_db(gh, _pulls)
    row = next(pull for pull in rows if pull.repo == REPO)
    assert (row.title, row.author, row.draft, row.head_branch) == (
        "Fix it",
        "alice",
        True,
        "fix/anything",
    )
    assert audit_actions(gh) == []


async def _pulls(db: AsyncSession) -> list[Pull]:
    return list(await db.scalars(select(Pull).order_by(Pull.number)))


def test_a_pull_that_changed_on_github_changes_here(gh: Settings, fake: FakeGitHub) -> None:
    pull = open_by_hand(fake)
    poll(gh)
    (before,) = run_db(gh, _pulls)

    pull.title, pull.head_sha = "Better words", "b" * 40
    poll(gh)

    (after,) = run_db(gh, _pulls)
    assert (after.pull_id, after.title, after.head_sha) == (
        before.pull_id,
        "Better words",
        "b" * 40,
    )


def test_other_peoples_text_is_bounded_and_on_one_line(gh: Settings, fake: FakeGitHub) -> None:
    open_by_hand(fake, title="a\x00b\n\u202ec" + "x" * 1000, author="e\u200bve", head="h" * 1000)

    poll(gh)

    (row,) = run_db(gh, _pulls)
    assert row.title == "ab c" + "x" * (pulls.MAX_TITLE_CHARS - 4)
    assert (row.author, len(row.head_branch)) == ("eve", pulls.MAX_BRANCH_CHARS)


@pytest.mark.parametrize(
    ("merged", "expected"),
    [(True, "merged"), (False, "closed")],
    ids=["merged", "closed"],
)
def test_the_poll_learns_what_became_of_a_pull_no_longer_open(
    gh: Settings, fake: FakeGitHub, merged: bool, expected: str
) -> None:
    pull = open_by_hand(fake)
    poll(gh)
    pull.state, pull.merged = "closed", merged

    poll(gh)
    fake.requests.clear()
    poll(gh)

    assert stored(gh) == {(REPO, pull.number): expected}
    # Read once: closed is the end of it.
    assert [r.path for r in fake.api_requests()] == [
        "/installation/repositories",
        "/repos/acme/widgets/pulls",
    ]


def test_one_repository_failing_does_not_stop_the_others_and_is_reported(
    gh: Settings, fake: FakeGitHub
) -> None:
    fake.repo("acme/aaa")
    pull = open_by_hand(fake)
    # The repositories, then the first one's pull requests.
    fake.scripted.extend(
        [
            (200, repositories(fake, "acme/aaa", SLUG), {}),
            (403, {"message": "Resource not accessible by integration"}, {}),
        ]
    )

    poll(gh)

    assert stored(gh) == {(REPO, pull.number): "open"}
    ((repo, reason),) = unreadable(gh)
    assert repo == "github.com/acme/aaa"
    assert "HTTP 403" in reason

    # It can be read again: no longer reported.
    poll(gh)
    assert unreadable(gh) == []


def installed(fake: FakeGitHub, *slugs: str) -> tuple[int, Any, dict[str, str]]:
    return 200, repositories(fake, *slugs), {}


NO_ANSWER: tuple[int, Any, dict[str, str]] = (502, {"message": "Server Error"}, {})


def test_a_repository_github_has_no_answer_for_does_not_stop_the_others(
    gh: Settings, fake: FakeGitHub
) -> None:
    pull = open_by_hand(fake)
    fake.repo("acme/aaa")
    fake.scripted.extend([installed(fake, "acme/aaa", SLUG), NO_ANSWER])

    poll(gh)

    assert stored(gh) == {(REPO, pull.number): "open"}
    assert unreadable(gh) == [("github.com/acme/aaa", "GitHub answered HTTP 502")]


def test_two_repositories_in_a_row_without_an_answer_end_the_poll(
    gh: Settings, fake: FakeGitHub
) -> None:
    """GitHub is down then. The next poll begins with the ones not tried."""
    slugs = ["acme/a", "acme/b", "acme/c", "acme/d"]
    pull = open_by_hand(fake, "acme/d")
    fake.scripted.extend([installed(fake, *slugs), NO_ANSWER, NO_ANSWER])

    poll(gh)

    assert [r.path for r in fake.api_requests()[1:]] == [f"/repos/{s}/pulls" for s in slugs[:2]]
    assert [repo for repo, _ in unreadable(gh)] == ["github.com/acme/a", "github.com/acme/b"]

    fake.requests.clear()
    fake.scripted.extend([installed(fake, *slugs), (200, [], {}), NO_ANSWER, NO_ANSWER])
    poll(gh)

    # c, d, then the two that failed last time, the first of which fails again.
    assert [r.path for r in fake.api_requests()[1:]] == [
        f"/repos/{s}/pulls" for s in ("acme/c", "acme/d", "acme/a")
    ]
    poll(gh)
    assert ("github.com/acme/d", pull.number) in stored(gh)
    assert unreadable(gh) == []


@pytest.mark.parametrize(
    "refusal",
    [
        (429, {"message": "API rate limit exceeded"}, {}),
        (401, {"message": "Bad credentials"}, {}),
    ],
    ids=["rate limit", "token"],
)
def test_a_used_up_limit_or_a_refused_token_ends_the_poll(
    gh: Settings, fake: FakeGitHub, refusal: tuple[int, Any, dict[str, str]]
) -> None:
    open_by_hand(fake)
    fake.scripted.extend([installed(fake, "acme/aaa", SLUG), refusal])

    poll(gh)

    assert len(fake.api_requests()) == 2
    # Not the repository's fault: it is not reported, and is first next time.
    assert unreadable(gh) == []
    poll(gh)
    assert [r.path for r in fake.api_requests()[3:5]] == [
        "/repos/acme/aaa/pulls",
        "/repos/acme/widgets/pulls",
    ]


def test_an_older_answer_never_replaces_a_newer_one(gh: Settings, fake: FakeGitHub) -> None:
    """A list read before the operator merged arrives after it."""
    pull = open_by_hand(fake, updated_at="2026-01-05T00:00:00Z")
    poll(gh)
    pull.merged, pull.updated_at = True, "2026-01-06T00:00:00Z"
    poll(gh)
    assert stored(gh) == {(REPO, pull.number): "merged"}

    pull.merged, pull.title, pull.updated_at = False, "stale", "2026-01-05T00:00:00Z"
    poll(gh)

    assert stored(gh) == {(REPO, pull.number): "merged"}
    assert run_db(gh, _pulls)[0].title != "stale"


def test_the_poll_keeps_the_default_branch_up_to_date(gh: Settings, fake: FakeGitHub) -> None:
    def default() -> str:
        return run_db(gh, lambda db: branches.default_branch(db, REPO))

    assert default() == "main"  # not read yet
    fake.repo(SLUG).default_branch = "trunk"
    poll(gh)
    assert default() == "trunk"

    # Changed on GitHub, in a repository Beacon follows already.
    fake.repo(SLUG).default_branch = "develop"
    poll(gh)
    assert default() == "develop"

    # Another repository takes the name: its default branch, not the old one's.
    fake.repo("acme/other").default_branch = "stable"
    fake.rename(SLUG, "acme/gizmos")
    fake.rename("acme/other", SLUG)
    poll(gh)
    assert default() == "stable"


# --- the poll: renamed repositories -----------------------------------------------------------

RENAMED = "github.com/acme/gizmos"


def test_a_renamed_repository_keeps_its_pulls_project_and_tasks(
    gh: Settings, fake: FakeGitHub
) -> None:
    add_project(gh, repos=[REPO])  # by the name its sessions report
    first = open_by_hand(fake)
    poll(gh)
    (before,) = run_db(gh, _pulls)
    assert before.project_id == "p1"

    fake.rename(SLUG, "acme/gizmos")
    add_task(gh)
    pull = fake.add_pull("acme/gizmos", head="beacon/t1")
    poll(gh)

    assert stored(gh) == {(RENAMED, first.number): "open", (RENAMED, pull.number): "open"}
    rows = run_db(gh, _pulls)
    assert rows[0].pull_id == before.pull_id
    assert [row.project_id for row in rows] == ["p1", "p1"]
    assert linked_number(gh) == pull.number
    # The project's name for it still reaches it: nothing to report.
    assert unreadable(gh) == []


def test_the_branch_of_a_renamed_repository_is_searched_under_the_new_name(
    gh: Settings, fake: FakeGitHub
) -> None:
    # Its repository is still called REPO there, and so it is in its new tasks.
    add_project(gh, repos=[REPO])
    poll(gh)
    fake.rename(SLUG, "acme/gizmos")
    poll(gh)
    add_task(gh)
    fake.repo("acme/gizmos").branches.add("beacon/t1")

    link(gh)

    linked = linked_pull(gh)
    assert linked is not None
    assert linked.repo == RENAMED


def test_a_name_given_to_another_repository_does_not_mix_their_pulls(
    gh: Settings, fake: FakeGitHub
) -> None:
    """Two repositories swap names, each with a pull request number 1."""
    mine = open_by_hand(fake, title="of the widgets")
    other = open_by_hand(fake, "acme/gizmos", title="of the gizmos")
    other.number = mine.number
    poll(gh)
    ids = {row.title: row.pull_id for row in run_db(gh, _pulls)}

    fake.rename(SLUG, "acme/tmp")
    fake.rename("acme/gizmos", SLUG)
    fake.rename("acme/tmp", "acme/gizmos")
    poll(gh)

    assert {row.pull_id: (row.repo, row.title) for row in run_db(gh, _pulls)} == {
        ids["of the widgets"]: (RENAMED, "of the widgets"),
        ids["of the gizmos"]: (REPO, "of the gizmos"),
    }


def test_the_pulls_of_a_repository_that_left_wait_when_its_name_is_reused(
    gh: Settings, fake: FakeGitHub
) -> None:
    mine = open_by_hand(fake, title="old")
    poll(gh)
    gone = fake.repos.pop(SLUG)
    fake.repo("acme/spacer")
    fake.repo(SLUG)
    new = open_by_hand(fake, title="new")
    new.number = mine.number
    poll(gh)

    assert stored(gh) == {(f"unknown/#{gone.id}", 1): "open", (REPO, 1): "open"}
    # The old link would open the other repository's pull request.
    assert {row.title: row.url for row in run_db(gh, _pulls)} == {
        "old": "",
        "new": f"https://{REPO}/pull/1",
    }

    # Back under another name: found again by GitHub's id.
    fake.repos["acme/gizmos"] = gone
    poll(gh)
    assert stored(gh) == {(RENAMED, 1): "open", (REPO, 1): "open"}
    assert {row.url for row in run_db(gh, _pulls)} == {
        f"https://{RENAMED}/pull/1",
        f"https://{REPO}/pull/1",
    }


def unreadable(settings: Settings) -> list[tuple[str, str]]:
    rows = fetch(settings, "SELECT repo, error FROM github_repos WHERE error IS NOT NULL")
    return [(row.repo, row.error) for row in rows]


def test_a_projects_repository_the_app_does_not_see_is_reported(
    gh: Settings, fake: FakeGitHub
) -> None:
    add_project(gh, repos=[REPO, "github.com/acme/private", "git.example.com/acme/elsewhere"])

    poll(gh)

    # Another host's repository is not this App's to see.
    assert unreadable(gh) == [("github.com/acme/private", sync.NOT_INSTALLED)]


def test_a_repository_the_app_was_removed_from_is_reported_while_a_pull_is_open_here(
    gh: Settings, fake: FakeGitHub
) -> None:
    open_by_hand(fake)
    poll(gh)
    fake.hidden.add(SLUG)

    poll(gh)

    assert unreadable(gh) == [(REPO, sync.NOT_INSTALLED)]


def test_github_down_ends_the_poll_quietly(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh, "a")
    fake.down = True

    poll(gh)

    # One attempt: the rest waits for the next period.
    assert len(fake.requests) == 1
    assert get_task(gh, "a").pull_id is None


def test_a_pull_belongs_to_the_project_that_owns_its_repository(
    gh: Settings, fake: FakeGitHub
) -> None:
    open_by_hand(fake)
    poll(gh)
    (row,) = run_db(gh, _pulls)
    assert row.project_id is None

    add_project(gh)
    run_db(gh, lambda db: project_repos.add_repo(db, OWNER, "demo", REPO))
    (row,) = run_db(gh, _pulls)
    assert row.project_id == "p1"

    run_db(gh, lambda db: project_repos.remove_repo(db, OWNER, "demo", REPO))
    (row,) = run_db(gh, _pulls)
    assert row.project_id is None


# --- the poll: tasks -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", [status for status in TaskStatus if status not in TERMINAL_TASK_STATUSES]
)
def test_the_poll_links_the_open_pull_of_a_tasks_branch(
    gh: Settings, fake: FakeGitHub, status: TaskStatus
) -> None:
    add_task(gh, status=status)
    pull = fake.add_pull(SLUG, head="beacon/t1")

    poll(gh)
    poll(gh)

    assert linked_number(gh) == pull.number
    assert audit_actions(gh) == [("task.pr_linked", "t1")]


def test_a_forks_branch_named_like_a_tasks_is_not_the_tasks(gh: Settings, fake: FakeGitHub) -> None:
    """Anybody may name a branch of their fork ``beacon/<task_id>``: linked, a
    merge of it would finish the task."""
    add_task(gh)
    pull = fake.add_pull(SLUG, head="beacon/t1", fork="mallory/widgets")

    poll(gh)

    assert stored(gh) == {(REPO, pull.number): "open"}
    assert get_task(gh).pull_id is None

    pull.merged = True
    poll(gh)
    assert get_task(gh).status is TaskStatus.REVIEW


def test_a_branch_of_another_repository_named_like_a_tasks_is_not_the_tasks(
    gh: Settings, fake: FakeGitHub
) -> None:
    add_task(gh)
    fake.add_pull("acme/gadgets", head="beacon/t1")

    poll(gh)

    assert get_task(gh).pull_id is None


def test_a_task_moves_on_to_a_newer_pull_of_its_branch(gh: Settings, fake: FakeGitHub) -> None:
    first = fake.add_pull(SLUG, head="beacon/t1", state="closed")
    add_task(gh, pr_number=first.number)
    second = fake.add_pull(SLUG, head="beacon/t1")

    poll(gh)

    assert linked_number(gh) == second.number
    assert stored(gh)[REPO, first.number] == "closed"


def test_the_poll_follows_the_pull_of_a_finished_task(gh: Settings, fake: FakeGitHub) -> None:
    pull = fake.add_pull(SLUG, head="beacon/t1", state="closed", merged=True)
    add_task(gh, status=TaskStatus.DONE, pr_number=pull.number)

    poll(gh)

    linked = linked_pull(gh)
    assert linked is not None
    assert linked.state == "merged"


def searched(fake: FakeGitHub) -> list[str]:
    """The branches GitHub was asked for one by one."""
    return [r.query["head"] for r in fake.api_requests() if "head" in r.query]


def test_the_poll_searches_only_for_tasks_in_review_without_an_open_pull(
    gh: Settings, fake: FakeGitHub
) -> None:
    pull = fake.add_pull(SLUG, head="beacon/linked")
    add_task(gh, "queued", status=TaskStatus.QUEUED)
    add_task(gh, "working", status=TaskStatus.IN_PROGRESS)
    add_task(gh, "merged", status=TaskStatus.DONE, pr_number=99, pr_state=PrState.MERGED)
    add_task(gh, "plain", branch=False)
    add_task(gh, "linked", pr_number=pull.number)
    add_task(gh, "unlinked")

    poll(gh)

    assert searched(fake) == ["acme:beacon/unlinked"]


def test_the_poll_opens_the_pull_of_a_pushed_branch(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh)
    fake.repo(SLUG).branches.add("beacon/t1")

    poll(gh)

    (opened,) = fake.repo(SLUG).pulls
    assert linked_number(gh) == opened.number
    assert audit_actions(gh) == [("task.pr_opened", "t1")]


def test_a_pull_github_cannot_serve_does_not_stop_the_search_for_tasks(
    gh: Settings, fake: FakeGitHub
) -> None:
    left = open_by_hand(fake)
    poll(gh)
    left.state = "closed"
    add_task(gh)
    fake.repo(SLUG).branches.add("beacon/t1")
    fake.scripted.extend([installed(fake, SLUG), (200, [], {}), NO_ANSWER])

    poll(gh)

    assert linked_number(gh) is not None
    # Its failure is still told.
    assert unreadable(gh) == [(REPO, "GitHub answered HTTP 502")]


def test_the_poll_takes_the_least_recently_searched_first(
    gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "BATCH", 2)
    add_task(gh, "recent", searched_ago=timedelta(minutes=1))
    add_task(gh, "old", searched_ago=timedelta(hours=1))
    add_task(gh, "never")

    poll(gh)

    assert searched(fake) == ["acme:beacon/never", "acme:beacon/old"]


def test_one_task_failing_does_not_stop_the_poll(gh: Settings, fake: FakeGitHub) -> None:
    add_task(gh, "lost")
    add_task(gh, "t1", searched_ago=timedelta(minutes=1))
    pull = fake.add_pull(SLUG, head="beacon/t1", state="closed", merged=True)
    fake.scripted.extend(
        [
            (200, repositories(fake, SLUG), {}),
            (200, [], {}),
            (404, {"message": "Not Found"}, {}),  # the first task's search
        ]
    )

    poll(gh)

    assert get_task(gh, "lost").pull_searched_at is not None
    # Opened and merged between two polls: found by the search, and done.
    assert linked_number(gh, "t1") == pull.number
    assert get_task(gh, "t1").status is TaskStatus.DONE


def deleting_client(
    gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch, task_id: str
) -> None:
    """GitHub on, but the first pull-request search also deletes ``task_id``:
    the owner deleting the task while the sync waits for GitHub."""

    class Deleting(GitHubClient):
        gone = False

        async def find_pull(self, repo: str, branch: str) -> Any:
            if not Deleting.gone:
                Deleting.gone = True
                await in_db(gh, lambda db: deletion.delete_task(db, OWNER, task_id))
            return await super().find_pull(repo, branch)

    monkeypatch.setattr(sync, "shared", lambda s: Deleting(s, transport=fake.transport()))


def test_a_task_deleted_during_the_poll_does_not_stop_the_rest(
    gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_task(gh, "gone")
    add_task(gh, "t1", searched_ago=timedelta(minutes=1))
    fake.repo(SLUG).branches.add("beacon/t1")
    deleting_client(gh, fake, monkeypatch, "gone")

    poll(gh)

    assert linked_number(gh) is not None


def test_a_task_deleted_while_its_pull_is_searched_gets_no_pull(
    gh: Settings, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delete lands after the search found nothing: the sync must not
    open a pull request for a task that no longer exists."""
    add_task(gh, "t1")
    fake.repo(SLUG).branches.add("beacon/t1")
    deleting_client(gh, fake, monkeypatch, "t1")

    link(gh)

    assert fake.repo(SLUG).pulls == []
    assert posts(fake) == []


def test_the_poll_is_scheduled_only_with_github_on(gh: Settings) -> None:
    item = schedule[sync.SYNC_JOB]

    assert item.when(gh)
    assert not item.when(gh.model_copy(update={"github_enabled": False}))


@pytest.mark.parametrize("state", [PrState.OPEN, PrState.MERGED])
def test_a_task_in_review_whose_pull_is_merged_is_done(
    gh: Settings, fake: FakeGitHub, state: PrState
) -> None:
    """Merged since the last poll, or stored as merged before the task came to review."""
    pull = fake.add_pull(SLUG, head="beacon/t1", state="closed", merged=True)
    add_task(gh, pr_number=pull.number, pr_state=state)

    poll(gh)

    assert get_task(gh).status is TaskStatus.DONE
    assert ("task.status", "t1") in audit_actions(gh)


def test_a_merged_pull_leaves_a_task_still_in_progress_alone(
    gh: Settings, fake: FakeGitHub
) -> None:
    pull = fake.add_pull(SLUG, head="beacon/t1", state="closed", merged=True)
    add_task(gh, status=TaskStatus.IN_PROGRESS, pr_number=pull.number)

    poll(gh)

    assert get_task(gh).status is TaskStatus.IN_PROGRESS
