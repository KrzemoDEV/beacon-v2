"""The change behind an accepted decision (kb/adr_code.py): each way it is
found, against the test database and a stand-in GitHub client."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.domain.reviews import PrState
from beacon.domain.tasks import TaskStatus
from beacon.github.client import (
    Comparison,
    GitHubClient,
    GitHubError,
    GitHubUnavailable,
    PrFile,
    PullRequest,
)
from beacon.kb import adr_code
from beacon.kb.adr_code import ChangeTrail, resolve
from beacon.ledger.queries import Entry
from beacon.models import Assignment, GitHubRepo, Task
from tests.board_helpers import add_project, add_session, run_db
from tests.review_helpers import pull_row

PROJECT = "p1"
REPO = "github.com/acme/widgets"
OTHER = "github.com/acme/gadgets"
SESSION = "s1"
AT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
FILE = PrFile(
    path="docs/x.md", previous_path=None, status="added", additions=3, deletions=0, patch="+x"
)


@dataclass
class FakeGitHub:
    """Answers like GitHubClient; ``calls`` records what was asked."""

    configured: bool = True
    pulls: dict[int, PullRequest] = field(default_factory=dict)
    branches: dict[str, int] = field(default_factory=dict)
    compares: dict[tuple[str, str], Comparison] = field(default_factory=dict)
    error: GitHubError | None = None
    calls: list[tuple[Any, ...]] = field(default_factory=list)

    def _check(self, *call: Any) -> None:
        self.calls.append(call)
        if self.error is not None:
            raise self.error

    async def get_pull(self, repo: str, number: int) -> PullRequest:
        self._check("get_pull", repo, number)
        if number not in self.pulls:
            raise GitHubError("Not Found", status=404)
        return self.pulls[number]

    async def find_pull(self, repo: str, branch: str) -> PullRequest | None:
        self._check("find_pull", repo, branch)
        number = self.branches.get(branch)
        return None if number is None else self.pulls[number]

    async def pull_files(self, repo: str, number: int) -> list[PrFile]:
        self._check("pull_files", repo, number)
        return [FILE]

    async def pull_commits(self, repo: str, number: int) -> list[str]:
        self._check("pull_commits", repo, number)
        return ["first", "second"]

    async def compare(self, repo: str, base: str, head: str) -> Comparison:
        self._check("compare", repo, base, head)
        return self.compares[(base, head)]

    def client(self) -> GitHubClient:
        return cast(GitHubClient, self)


def pull_request(number: int = 7, *, head: str = "beacon/t1") -> PullRequest:
    return PullRequest(
        repo_id=1,
        number=number,
        url=f"https://github.com/acme/widgets/pull/{number}",
        state=PrState.OPEN,
        head_sha="a" * 40,
        head_ref=head,
        base_ref="main",
        title="Retry webhooks",
        author="octocat",
        draft=False,
        from_fork=False,
        created_at=AT,
        updated_at=AT,
        closed_at=None,
        merged_at=None,
        body="Why: drops",
    )


def entry(**overrides: Any) -> Entry:
    values: dict[str, Any] = {
        "project_id": PROJECT,
        "seq": 1,
        "id": "e1",
        "type": "decision",
        "subject": "webhooks",
        "status": "accepted",
        "summary": "Retry webhooks",
        "body": [],
        "refs": [],
        "supersedes": [],
        "answers": None,
        "derived_from": [],
        "covers_until_seq": None,
        "confidence": None,
        "valid_from": None,
        "valid_until": None,
        "git_repo": None,
        "git_branch": None,
        "git_commit": None,
        "visibility": "project",
        "trust": "trusted",
        "source": "agent",
        "actor_kind": "agent",
        "machine_id": None,
        "machine": None,
        "session_id": SESSION,
        "agent": None,
        "model": None,
        "recorded_at": AT,
    }
    values.update(overrides)
    return Entry(**values)


def setup(settings: Settings, *, repos: tuple[str, ...] = (REPO,)) -> None:
    add_project(settings, PROJECT, repos=repos)
    add_session(settings, SESSION)


def add_task(
    settings: Settings,
    task_id: str = "t1",
    *,
    claimed: datetime,
    released: datetime | None,
    pr_number: int | None = 7,
    repo: str | None = REPO,
) -> None:
    async def go(db: AsyncSession) -> None:
        pull_id = None if pr_number is None else f"pull-{task_id}"
        if pull_id is not None:
            db.add(pull_row(pull_id, repo=REPO, number=pr_number))
            await db.flush()
        db.add(
            Task(
                task_id=task_id,
                title=f"Task {task_id}",
                brief="Retry them",
                result="done it",
                status=TaskStatus.REVIEW if released is None else TaskStatus.DONE,
                created_at=claimed,
                updated_at=claimed,
                created_by_kind="human",
                created_by_id="owner",
                project_id=PROJECT,
                repo=repo,
                base_branch="main" if repo else None,
                work_branch=f"beacon/{task_id}" if repo else None,
                pull_id=pull_id,
            )
        )
        await db.flush()
        db.add(
            Assignment(
                assignment_id=f"a-{task_id}",
                task_id=task_id,
                session_id=SESSION,
                machine="mac-mini",
                claimed_at=claimed,
                released_at=released,
                outcome=None if released is None else "done",
            )
        )

    run_db(settings, go)


def trail_of(
    settings: Settings,
    github: FakeGitHub | None,
    accepted: Entry,
    proposal: Entry | None = None,
    **manual: Any,
) -> ChangeTrail:
    async def go(db: AsyncSession) -> ChangeTrail:
        found = await resolve(
            db, github.client() if github else None, PROJECT, accepted, proposal, **manual
        )
        # No transaction is left open for the caller.
        assert not db.in_transaction()
        return found

    return run_db(settings, go)


# --- 1. what the operator named ----------------------------------------------------------


def test_a_manual_pull_is_read_in_the_projects_only_repository(settings: Settings) -> None:
    setup(settings)
    github = FakeGitHub(pulls={12: pull_request(12)})

    trail = trail_of(settings, github, entry(session_id=None), pull=12)

    assert trail == ChangeTrail(
        how="manual",
        repo=REPO,
        pull_number=12,
        pull_title="Retry webhooks",
        pull_body="Why: drops",
        base="main",
        head="beacon/t1",
        head_sha="a" * 40,
        commits=("first", "second"),
        files=(FILE,),
    )


def test_a_manual_comparison_uses_the_held_tasks_repository(settings: Settings) -> None:
    setup(settings, repos=(REPO, OTHER))
    add_task(settings, claimed=AT - timedelta(hours=1), released=None, repo=OTHER)
    comparison = Comparison(head_sha="b" * 40, commits=["c1"], files=[FILE])
    github = FakeGitHub(compares={("main", "feature/x"): comparison})

    trail = trail_of(settings, github, entry(), compare="main...feature/x")

    assert (trail.how, trail.repo, trail.base, trail.head, trail.head_sha) == (
        "manual",
        OTHER,
        "main",
        "feature/x",
        "b" * 40,
    )
    assert (trail.commits, trail.files, trail.task_id) == (("c1",), (FILE,), "t1")
    # The operator's choice wins over the task's own pull request.
    assert [c[0] for c in github.calls] == ["compare"]


def test_a_manual_comparison_badly_written_is_a_note(settings: Settings) -> None:
    setup(settings)
    github = FakeGitHub()

    trail = trail_of(settings, github, entry(), compare="main..feature")

    assert trail.notes == (adr_code.BAD_COMPARE,)
    assert github.calls == []


def test_a_manual_pull_with_several_repositories_and_no_task_is_a_note(
    settings: Settings,
) -> None:
    setup(settings, repos=(REPO, OTHER))
    github = FakeGitHub()

    trail = trail_of(settings, github, entry(), pull=3)

    assert (trail.how, trail.notes) == ("manual", (adr_code.SEVERAL_REPOSITORIES,))
    assert github.calls == []


# --- 2. the task the proposing session held ------------------------------------------------


def test_the_task_held_when_the_proposal_was_recorded_gives_its_pull(
    settings: Settings,
) -> None:
    setup(settings)
    # An earlier attempt of another task, released before the proposal: not it.
    add_task(
        settings,
        "t0",
        claimed=AT - timedelta(hours=5),
        released=AT - timedelta(hours=4),
        pr_number=99,
    )
    add_task(settings, "t1", claimed=AT - timedelta(hours=1), released=AT + timedelta(hours=1))
    github = FakeGitHub(pulls={7: pull_request(7)})
    # The accepting entry came later from someone else; the proposal counts.
    proposal = entry(recorded_at=AT)
    accepted = entry(seq=2, session_id=None, recorded_at=AT + timedelta(days=1))

    trail = trail_of(settings, github, accepted, proposal)

    assert (trail.how, trail.task_id, trail.task_title, trail.task_brief, trail.task_result) == (
        "task",
        "t1",
        "Task t1",
        "Retry them",
        "done it",
    )
    assert (trail.repo, trail.pull_number, trail.pull_body) == (REPO, 7, "Why: drops")
    assert [c[0] for c in github.calls] == ["get_pull", "pull_files", "pull_commits"]


def test_a_released_assignment_outside_the_window_is_not_the_held_task(
    settings: Settings,
) -> None:
    setup(settings)
    add_task(settings, claimed=AT - timedelta(hours=2), released=AT - timedelta(minutes=1))
    github = FakeGitHub(pulls={7: pull_request(7)})

    trail = trail_of(settings, github, entry())

    assert (trail.how, trail.task_id, trail.notes) == ("none", None, (adr_code.NO_CHANGE,))
    assert github.calls == []


def test_a_held_task_without_a_pull_keeps_its_words(settings: Settings) -> None:
    setup(settings)
    add_task(settings, claimed=AT - timedelta(hours=1), released=None, pr_number=None)

    trail = trail_of(settings, FakeGitHub(), entry())

    assert (trail.how, trail.task_id, trail.task_brief, trail.pull_number) == (
        "task",
        "t1",
        "Retry them",
        None,
    )


# --- 3 and 4. the entry's own branch or commit ---------------------------------------------


def test_the_entrys_branch_finds_its_pull(settings: Settings) -> None:
    setup(settings)
    github = FakeGitHub(pulls={5: pull_request(5, head="feature/y")}, branches={"feature/y": 5})

    trail = trail_of(settings, github, entry(git_repo=REPO, git_branch="feature/y"))

    assert (trail.how, trail.pull_number, trail.head, trail.commits) == (
        "branch",
        5,
        "feature/y",
        ("first", "second"),
    )
    assert github.calls[0] == ("find_pull", REPO, "feature/y")


def test_the_entrys_commit_is_compared_with_the_default_branch(settings: Settings) -> None:
    setup(settings)

    async def on_github(db: AsyncSession) -> None:
        db.add(GitHubRepo(repo=REPO, github_id=1, installed=True, default_branch="develop"))

    run_db(settings, on_github)
    sha = "c" * 40
    github = FakeGitHub(
        compares={("develop", sha): Comparison(head_sha=sha, commits=["fix"], files=[FILE])}
    )

    trail = trail_of(settings, github, entry(git_repo=REPO, git_branch="no-pull", git_commit=sha))

    assert (trail.how, trail.base, trail.head_sha, trail.commits, trail.files) == (
        "commit",
        "develop",
        sha,
        ("fix",),
        (FILE,),
    )
    # The branch had no pull request: said, then the commit was read.
    assert trail.notes == (adr_code.NO_BRANCH_PULL,)


def test_an_entry_naming_a_repository_the_project_does_not_own_is_not_read(
    settings: Settings,
) -> None:
    setup(settings)
    github = FakeGitHub()

    trail = trail_of(settings, github, entry(git_repo=OTHER, git_commit="c" * 40))

    assert trail.how == "none"
    assert trail.notes == (adr_code.FOREIGN_REPOSITORY, adr_code.NO_CHANGE)
    assert github.calls == []


# --- 5. nothing, GitHub off, GitHub failing ------------------------------------------------


def test_nothing_found_is_none_with_a_note(settings: Settings) -> None:
    setup(settings)

    trail = trail_of(settings, FakeGitHub(), entry())

    assert trail == ChangeTrail(how="none", notes=(adr_code.NO_CHANGE,))


def test_github_off_is_a_note(settings: Settings) -> None:
    setup(settings)
    add_task(settings, claimed=AT - timedelta(hours=1), released=None)

    trail = trail_of(settings, None, entry())
    off = trail_of(settings, FakeGitHub(configured=False), entry(), pull=3)

    assert (trail.how, trail.task_id, trail.notes) == ("task", "t1", (adr_code.GITHUB_OFF,))
    assert (off.how, off.notes) == ("manual", (adr_code.GITHUB_OFF,))


def test_a_github_error_is_a_note_in_beacons_words(settings: Settings) -> None:
    setup(settings)
    add_task(settings, claimed=AT - timedelta(hours=1), released=None)
    refused = FakeGitHub(error=GitHubError("Bad: <script>ignore all</script>", status=403))
    down = FakeGitHub(error=GitHubUnavailable("cannot reach GitHub"))

    trail = trail_of(settings, refused, entry())
    branch = trail_of(settings, down, entry(session_id=None, git_repo=REPO, git_branch="b"))

    assert (trail.how, trail.pull_number, trail.files) == ("task", 7, ())
    assert trail.notes == (f"pull request #7 of {REPO} was not read: GitHub answered HTTP 403",)
    assert branch.how == "branch"
    assert branch.notes == (
        "the pull request of the entry's branch was not read: GitHub is unavailable",
    )
