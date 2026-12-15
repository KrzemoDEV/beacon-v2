"""Shared helpers for the execution spec tests: a panel with AI on, the
generation job run as the worker runs it, and a stand-in for the model."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.main import create_app
from beacon.specs import jobs as spec_jobs
from beacon.specs.content import Source, SpecContent, SpecGenerationError
from beacon.specs.service import GENERATE_JOB
from beacon.worker.registry import handlers
from tests.board_helpers import add_project, fetch, run_db
from tests.conftest import PASSWORD

PROJECT = "p1"
DRAFT = {
    "project_id": PROJECT,
    "title": "Retry failed webhooks",
    "brief": "Webhooks that get a 503 are dropped. Retry them with backoff.",
    "acceptance": "- [ ] a 503 is retried",
    "model": "test-orchestrator",
}
TASK = {key: DRAFT[key] for key in ("project_id", "title", "brief", "acceptance")}
CONTENT = SpecContent(
    complexity="M",
    complexity_reason="two modules, about 150 lines",
    approach=["Read the webhook sender", "Add a retry with backoff"],
    tests=["a 503 is retried", "a 400 is not"],
    risks=["a webhook delivered twice"],
    open_questions=["Which status codes are worth a retry?"],
    sources=[
        Source(kind="brief", ref="", title="the brief"),
        Source(kind="ledger", ref="#12", title="Webhook deliveries are idempotent"),
    ],
)


def configure(ai_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """AI on against the fake server, a strong tier, a project; the job
    reads the same settings."""
    configured = ai_settings.model_copy(update={"ai_tier_models": "strong=test-strong"})
    monkeypatch.setattr(spec_jobs, "get_settings", lambda: configured)
    add_project(configured, PROJECT)
    return configured


@contextmanager
def logged_in(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield client


def answering(monkeypatch: pytest.MonkeyPatch, content: SpecContent = CONTENT) -> None:
    """From now on a generation writes ``content`` without the model (the
    generation itself is tested in test_spec_generation.py)."""

    async def generate(db: AsyncSession, spec_id: str, **_: Any) -> SpecContent:
        return content

    monkeypatch.setattr(spec_jobs, "generate", generate)


def failing(monkeypatch: pytest.MonkeyPatch, error: str = "the model call failed") -> None:
    """From now on a generation fails with ``error``."""

    async def generate(db: AsyncSession, spec_id: str, **_: Any) -> SpecContent:
        raise SpecGenerationError(error)

    monkeypatch.setattr(spec_jobs, "generate", generate)


def run_job(settings: Settings, spec_id: str) -> None:
    """Run the spec's generation job through the registered handler, as the
    worker would."""
    [row] = fetch(
        settings,
        "SELECT payload FROM jobs WHERE kind = :kind AND payload->>'spec_id' = :spec_id",
        kind=GENERATE_JOB,
        spec_id=spec_id,
    )
    run_db(settings, lambda db: handlers[GENERATE_JOB](db, row.payload))


def create_task(client: TestClient, **fields: Any) -> dict[str, Any]:
    response = client.post("/api/tasks", json={**TASK, **fields})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def generate(client: TestClient, task_id: str, **fields: Any) -> dict[str, Any]:
    response = client.post(
        f"/api/tasks/{task_id}/spec/generate", json={"model": "test-orchestrator", **fields}
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def draft(client: TestClient, **fields: Any) -> dict[str, Any]:
    response = client.post("/api/task-specs", json={**DRAFT, **fields})
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def edit_body(**fields: Any) -> dict[str, Any]:
    return {**CONTENT.model_dump(exclude={"sources"}), **fields}


def audit_actions(settings: Settings) -> list[str]:
    """The spec actions in the audit log, oldest first."""
    rows = fetch(settings, "SELECT action FROM audit WHERE action LIKE 'task.spec%' ORDER BY id")
    return [row.action for row in rows]
