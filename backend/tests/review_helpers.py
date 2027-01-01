"""Shared helpers for the code-review tests: a pull request on the fake GitHub
and in Beacon, with or without a task, and a logged-in panel whose GitHub client talks
to that fake."""

import io
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.deps import get_github
from beacon.config import Settings
from beacon.domain.reviews import work_branch
from beacon.domain.status import SessionStatus
from beacon.domain.tasks import TaskStatus
from beacon.github.client import GitHubClient
from beacon.main import create_app
from beacon.models import (
    AgentConnection,
    AgentSession,
    Assignment,
    AuditEntry,
    Project,
    Pull,
    ReviewFinding,
    ReviewRun,
    Task,
)
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, run_db
from tests.conftest import PASSWORD, enroll_machine, issue_agent_credential
from tests.fakes.github_server import FakeFile, FakeGitHub, FakePull, github_settings

REPO = "github.com/acme/widgets"
SLUG = "acme/widgets"
TASK = "t1"
# The id Beacon gave the task's pull request.
PULL = "pull-1"
REVIEW_URL = f"/api/pulls/{PULL}/review"
HEAD = "a" * 40

# Old lines 10-13 (LEFT), new lines 10-14 (RIGHT); old 11 was removed, new
# 11 and 12 were added.
APP_PATCH = """\
@@ -10,4 +10,5 @@ def greet(name):
     greeting = "hello"
-    print(greeting)
+    message = f"{greeting}, {name}"
+    print(message)
     return name
 """
# src/app.py after the change: APP_PATCH's lines 10-14, and what is above them.
APP_SOURCE = '''\
"""Greetings."""

import logging

LOG = logging.getLogger(__name__)



def greet(name):
    greeting = "hello"
    message = f"{greeting}, {name}"
    print(message)
    return name

'''


def repo_archive(files: dict[str, str]) -> bytes:
    """GitHub's tarball of a repository holding ``files``: everything under
    one top-level directory."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"acme-widgets-0a1b2c3/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def github_on(base: Settings, key_pair: tuple[bytes, bytes], tmp_path: Path) -> Settings:
    key_file = tmp_path / "app.pem"
    key_file.write_bytes(key_pair[0])
    return github_settings(base, key_file)


def open_pull(fake: FakeGitHub, *, head_sha: str = HEAD) -> FakePull:
    """The task's pull request, with a text file and a binary one."""
    pull = fake.add_pull(SLUG, head=work_branch(TASK), base="main", head_sha=head_sha)
    fake.repo(SLUG).files[pull.number] = [
        FakeFile("src/app.py", additions=2, deletions=1, patch=APP_PATCH),
        FakeFile("logo.png", status="added", additions=0, deletions=0, patch=None),
    ]
    return pull


def pull_row(pull_id: str = PULL, **overrides: Any) -> Pull:
    """A pull request as the sync stores it: open, from the task's branch."""
    now = datetime.now(UTC)
    number = overrides.get("number", 1)
    repo = overrides.get("repo", REPO)
    values: dict[str, Any] = {
        "repo": repo,
        "number": number,
        "title": "work",
        "author": "octocat",
        "url": f"https://{repo}/pull/{number}",
        "state": "open",
        "draft": False,
        "from_fork": False,
        "base_branch": "main",
        "head_branch": work_branch(TASK),
        "head_sha": HEAD,
        # Not later than what the fake GitHub says: newer data is never overwritten.
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        "checked_at": now,
    }
    return Pull(pull_id=pull_id, **{**values, **overrides})


def add_pull(settings: Settings, pull_id: str = PULL, **overrides: Any) -> None:
    async def go(db: AsyncSession) -> None:
        db.add(pull_row(pull_id, **overrides))

    run_db(settings, go)


def add_task(settings: Settings, *, project_id: str | None = None) -> None:
    """The task and its pull request, linked."""

    async def go(db: AsyncSession) -> None:
        now = datetime.now(UTC)
        db.add(pull_row(project_id=project_id))
        await db.flush()
        db.add(
            Task(
                task_id=TASK,
                title="Greet by name",
                brief="do it",
                status=TaskStatus.REVIEW,
                created_at=now,
                updated_at=now,
                created_by_kind="human",
                created_by_id="owner",
                project_id=project_id,
                repo=REPO,
                base_branch="main",
                work_branch=work_branch(TASK),
                pull_id=PULL,
            )
        )

    run_db(settings, go)


def add_project(settings: Settings, guidelines: str | None) -> str:
    async def go(db: AsyncSession) -> None:
        db.add(
            Project(
                project_id="p1",
                slug="widgets",
                name="widgets",
                created_at=datetime.now(UTC),
                review_guidelines=guidelines,
            )
        )

    run_db(settings, go)
    return "p1"


def add_assignment(
    settings: Settings, session_id: str, *, claimed_ago: timedelta, assignment_id: str
) -> None:
    """A finished attempt of the task by ``session_id`` (made if missing)."""

    async def go(db: AsyncSession) -> None:
        now = datetime.now(UTC)
        if await db.get(AgentSession, session_id) is None:
            db.add(
                AgentSession(
                    session_id=session_id,
                    machine="mac-mini",
                    tool="claude-code",
                    status=SessionStatus.IDLE,
                    first_seen_at=now,
                    last_event_at=now,
                    last_event_received_at=now,
                    news_at=now,
                )
            )
            await db.flush()
        db.add(
            Assignment(
                assignment_id=assignment_id,
                task_id=TASK,
                session_id=session_id,
                machine="mac-mini",
                claimed_at=now - claimed_ago,
                released_at=now - claimed_ago + timedelta(minutes=1),
                outcome="done",
            )
        )

    run_db(settings, go)


def get_task(settings: Settings) -> Task:
    async def go(db: AsyncSession) -> Task:
        task = await db.get(Task, TASK)
        assert task is not None
        return task

    return run_db(settings, go)


def get_pull(settings: Settings, pull_id: str = PULL) -> Pull:
    async def go(db: AsyncSession) -> Pull:
        pull = await db.get(Pull, pull_id)
        assert pull is not None
        return pull

    return run_db(settings, go)


def audit_actions(settings: Settings) -> list[str]:
    async def go(db: AsyncSession) -> list[str]:
        return list(await db.scalars(select(AuditEntry.action).order_by(AuditEntry.id)))

    return run_db(settings, go)


@contextmanager
def panel(settings: Settings, fake: FakeGitHub) -> Iterator[TestClient]:
    """A logged-in client of an app whose GitHub client talks to ``fake``."""
    app = create_app(settings)
    github = GitHubClient(settings, transport=fake.transport())
    app.dependency_overrides[get_github] = lambda: github
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield client


@dataclass(frozen=True)
class Reviewer:
    """A machine whose agent runs reviews, as far as Beacon can tell."""

    machine_id: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def connect_reviewer(
    client: TestClient, settings: Settings, name: str = "studio", **capabilities: Any
) -> Reviewer:
    """Enroll a machine, switch its agent on and record it as connected. No
    socket: what Beacon sends it stays in ``agent_actions``."""
    enroll_machine(client, name)
    machine_id = fetch(settings, "SELECT machine_id FROM machines WHERE name = :n", n=name)[0][0]
    token = issue_agent_credential(client, machine_id)
    client.patch(f"/api/machines/{machine_id}/agent", json={"enabled": True}).raise_for_status()

    async def go(db: AsyncSession) -> None:
        now = datetime.now(UTC)
        db.add(
            AgentConnection(
                machine_id=machine_id,
                conn_id=name,
                connected_at=now,
                last_heartbeat_at=now,
                agent_version="1",
                protocol_version=1,
                platform="darwin",
                capabilities={"review_pull": True, **capabilities},
            )
        )

    run_db(settings, go)
    return Reviewer(machine_id, token)


def work(settings: Settings, kind: str, **payload: Any) -> None:
    """Run one job of ``kind``, as the worker would."""
    run_db(settings, lambda db: handlers[kind](job_context(db, payload, settings)))


def queued_jobs(settings: Settings, kind: str) -> list[dict[str, Any]]:
    return [
        row.payload
        for row in fetch(
            settings,
            "SELECT payload FROM jobs WHERE kind = :kind AND finished_at IS NULL ORDER BY id",
            kind=kind,
        )
    ]


def add_run(settings: Settings, run_id: str, *, pull_id: str = PULL, **fields: Any) -> None:
    """A run as its row; by default done, without a brief, at the head."""

    async def go(db: AsyncSession) -> None:
        values: dict[str, Any] = {
            "commit_sha": HEAD,
            "base_branch": "main",
            "model": "vendor/model",
            "brief": "without",
            "status": "done",
            "created_at": datetime.now(UTC),
            **fields,
        }
        db.add(ReviewRun(run_id=run_id, pull_id=pull_id, **values))

    run_db(settings, go)


def add_finding(settings: Settings, finding_id: str, run_id: str, **fields: Any) -> None:
    async def go(db: AsyncSession) -> None:
        values: dict[str, Any] = {
            "position": 0,
            "severity": "high",
            "title": "Wrong greeting",
            "file": "src/app.py",
            "line": 11,
            "failure": "An empty name prints a comma.",
            "state": "open",
            **fields,
        }
        db.add(ReviewFinding(finding_id=finding_id, run_id=run_id, **values))

    run_db(settings, go)


def report(findings: list[dict[str, Any]] | None = None, **fields: Any) -> dict[str, Any]:
    """What a machine posts about a run; by default, that it found nothing."""
    return {
        "findings": [] if findings is None and "error" not in fields else findings,
        "error": None,
        "seconds": 412,
        "cost_usd": 0.84,
        "tokens": {"input": 100, "output": 20, "cache_read": 5, "cache_write": 3},
        "tool_calls": 57,
        "blocked_calls": 1,
        **fields,
    }


FOUND = {
    "title": "Wrong greeting",
    "severity": "high",
    "file": "src/app.py",
    "line": 11,
    "failure": "An empty name prints a comma.",
}


def draft(
    client: TestClient, line: int = 11, side: str = "RIGHT", **overrides: Any
) -> dict[str, Any]:
    body = {"path": "src/app.py", "line": line, "side": side, "body": "Name this better."}
    body.update(overrides)
    response = client.post(f"{REVIEW_URL}/comments", json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created
