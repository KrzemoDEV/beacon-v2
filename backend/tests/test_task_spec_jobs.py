"""The execution spec's worker side: the generation job's states, the stale
sweep, the frames the panel follows, draft cleanup, the one-open and
one-current invariants under concurrency, and who may write a spec."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import OWNER, Principal
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden, NotFound
from beacon.specs import jobs as spec_jobs
from beacon.specs import service
from beacon.specs.content import SpecContent, SpecEdit, SpecGenerationError
from beacon.specs.context import SpecInputs
from beacon.specs.service import DraftRequest
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, in_db, race_a_delete, run_db, session_principal
from tests.spec_helpers import (
    CONTENT,
    DRAFT,
    answering,
    configure,
    create_task,
    draft,
    generate,
    logged_in,
    run_job,
)
from tests.test_bus import Bench, run

HOUSEKEEPING = "task_spec_housekeeping"


@pytest.fixture
def on(ai_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return configure(ai_settings, monkeypatch)


@pytest.fixture
def panel(on: Settings) -> Iterator[TestClient]:
    with logged_in(on) as client:
        yield client


def spec_row(settings: Settings, spec_id: str) -> Any:
    rows = fetch(
        settings,
        "SELECT status, error, started_at, finished_at, is_current, complexity "
        "FROM task_specs WHERE spec_id = :id",
        id=spec_id,
    )
    return rows[0] if rows else None


def backdate(settings: Settings, spec_id: str, by: timedelta) -> None:
    fetch(
        settings,
        "UPDATE task_specs SET created_at = created_at - CAST(:by AS interval), "
        "started_at = started_at - CAST(:by AS interval) WHERE spec_id = :id RETURNING 1",
        by=by,
        id=spec_id,
    )


def drop_job(settings: Settings, spec_id: str) -> None:
    """The spec's job is gone from the queue: nobody will finish the spec."""
    fetch(
        settings,
        "DELETE FROM jobs WHERE kind = :kind AND payload->>'spec_id' = :id RETURNING 1",
        kind=service.GENERATE_JOB,
        id=spec_id,
    )


# --- the job ------------------------------------------------------------------------------


def test_a_generation_by_the_model_is_stored_with_its_times(
    panel: TestClient, on: Settings
) -> None:
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]

    run_job(on, spec_id)

    row = spec_row(on, spec_id)
    assert (row.status, row.error, row.complexity, row.is_current) == ("done", None, "M", True)
    assert row.started_at is not None and row.finished_at >= row.started_at
    spec = panel.get(f"/api/tasks/{task_id}").json()["spec"]
    assert (spec["state"], spec["model"]) == ("generated", "test-orchestrator")


def test_a_generation_reads_the_text_it_was_asked_about(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[SpecInputs] = []

    async def generate_spec(
        db: AsyncSession, spec_id: str, *, inputs: SpecInputs, settings: Settings
    ) -> SpecContent:
        seen.append(inputs)
        return CONTENT

    monkeypatch.setattr(spec_jobs, "generate", generate_spec)
    spec_id = draft(panel)["spec_id"]

    run_job(on, spec_id)

    [inputs] = seen
    assert (inputs.spec_id, inputs.task_id, inputs.project_id) == (
        spec_id,
        None,
        DRAFT["project_id"],
    )
    assert (inputs.title, inputs.brief, inputs.acceptance) == (
        DRAFT["title"],
        DRAFT["brief"],
        DRAFT["acceptance"],
    )
    assert inputs.model == DRAFT["model"]
    # A draft is done but never current: it has no task yet.
    assert (spec_row(on, spec_id).status, spec_row(on, spec_id).is_current) == ("done", False)


def test_an_overlong_error_is_clipped(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(db: AsyncSession, spec_id: str, **_: Any) -> SpecContent:
        raise SpecGenerationError("x" * 5000)

    monkeypatch.setattr(spec_jobs, "generate", failing)
    spec_id = draft(panel)["spec_id"]

    run_job(on, spec_id)

    assert len(spec_row(on, spec_id).error) == 500


def test_a_spec_deleted_before_its_job_runs_is_left_alone(panel: TestClient, on: Settings) -> None:
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]
    panel.delete(f"/api/tasks/{task_id}/spec")

    run_job(on, spec_id)

    assert spec_row(on, spec_id) is None


def test_a_late_finisher_cannot_undo_a_stale_failure(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]

    async def sweep(other: AsyncSession) -> None:
        await other.execute(
            text(
                "UPDATE jobs SET failed_at = now() WHERE kind = :kind AND payload->>'spec_id' = :id"
            ),
            {"kind": service.GENERATE_JOB, "id": spec_id},
        )
        await handlers[HOUSEKEEPING](job_context(other, {}, on))

    async def slow(db: AsyncSession, spec_id: str, **_: Any) -> SpecContent:
        # Meanwhile the lease runs out: another worker gives the job up, and
        # its sweep the generation.
        await in_db(on, sweep)
        return CONTENT

    monkeypatch.setattr(spec_jobs, "generate", slow)

    run_job(on, spec_id)

    row = spec_row(on, spec_id)
    assert (row.status, row.error, row.is_current) == ("failed", service.STALE_ERROR, False)


# --- the stale sweep ----------------------------------------------------------------------


def test_a_generation_lost_by_the_worker_does_not_block_the_next(
    panel: TestClient, on: Settings
) -> None:
    task_id = create_task(panel)["task_id"]
    lost = generate(panel, task_id)["spec_id"]
    backdate(on, lost, service.STALE_AFTER + timedelta(minutes=1))
    drop_job(on, lost)

    generate(panel, task_id)

    assert (spec_row(on, lost).status, spec_row(on, lost).error) == (
        "failed",
        service.STALE_ERROR,
    )


def test_a_generation_whose_job_the_worker_gave_up_on_fails_at_once(
    panel: TestClient, on: Settings
) -> None:
    # A worker restarted mid-call: the job's lease ran out on its last attempt.
    task_id = create_task(panel)["task_id"]
    lost = generate(panel, task_id)["spec_id"]
    waiting = generate(panel, create_task(panel)["task_id"])["spec_id"]
    fetch(
        on,
        "UPDATE jobs SET failed_at = now() WHERE kind = :kind AND payload->>'spec_id' = :id "
        "RETURNING 1",
        kind=service.GENERATE_JOB,
        id=lost,
    )

    run_db(on, lambda db: handlers[HOUSEKEEPING](job_context(db, {}, on)))

    assert (spec_row(on, lost).status, spec_row(on, lost).error) == (
        "failed",
        service.STALE_ERROR,
    )
    assert spec_row(on, waiting).status == "queued"


def test_a_generation_still_in_time_is_not_given_up(panel: TestClient, on: Settings) -> None:
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]
    backdate(on, spec_id, service.STALE_AFTER - timedelta(minutes=1))
    drop_job(on, spec_id)

    run_db(on, lambda db: handlers[HOUSEKEEPING](job_context(db, {}, on)))

    assert spec_row(on, spec_id).status == "queued"


def test_a_generation_that_waits_long_for_its_turn_is_not_lost(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The requested lane runs one job at a time, so a healthy job may wait
    longer than ``STALE_AFTER`` behind others."""
    answering(monkeypatch)
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]
    backdate(on, spec_id, service.STALE_AFTER + timedelta(minutes=1))

    run_db(on, lambda db: handlers[HOUSEKEEPING](job_context(db, {}, on)))

    assert spec_row(on, spec_id).status == "queued"
    again = panel.post(f"/api/tasks/{task_id}/spec/generate", json={"model": "test-orchestrator"})
    assert (again.status_code, again.json()["code"]) == (409, "spec_generating")
    run_job(on, spec_id)
    assert spec_row(on, spec_id).status == "done"


def test_housekeeping_fails_lost_generations_and_deletes_old_drafts(
    panel: TestClient, on: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(monkeypatch)
    old_draft = draft(panel)["spec_id"]
    run_job(on, old_draft)
    attached = draft(panel)["spec_id"]
    run_job(on, attached)
    create_task(panel, spec_id=attached)
    fresh_draft = draft(panel)["spec_id"]
    lost_draft = draft(panel)["spec_id"]
    for spec_id in (old_draft, attached):
        backdate(on, spec_id, timedelta(days=8))
    backdate(on, lost_draft, service.STALE_AFTER + timedelta(minutes=1))
    drop_job(on, lost_draft)

    run_db(on, lambda db: handlers[HOUSEKEEPING](job_context(db, {}, on)))

    assert spec_row(on, old_draft) is None
    assert spec_row(on, attached).status == "done"
    assert spec_row(on, fresh_draft).status == "queued"
    assert spec_row(on, lost_draft).status == "failed"


# --- frames -------------------------------------------------------------------------------


def test_a_tasks_spec_changes_send_its_task_frame(on: Settings, panel: TestClient) -> None:
    task_id = create_task(panel)["task_id"]
    frame = {"type": "task", "task_id": task_id, "status": "queued"}

    async def scenario(b: Bench) -> None:
        spec = await in_db(
            on,
            lambda db: service.request_generation(
                db, OWNER, task_id, model="test-orchestrator", replace_edits=False, settings=on
            ),
        )
        assert await b.next() == frame
        payload = {"spec_id": spec.spec_id, "title": "t", "brief": "b"}
        await in_db(on, lambda db: handlers[service.GENERATE_JOB](job_context(db, payload, on)))
        # Running, then done (the fake model's plan).
        assert [await b.next(), await b.next()] == [frame, frame]

    run(on, scenario)


def test_a_drafts_changes_send_a_task_spec_frame(on: Settings) -> None:
    request = DraftRequest.model_validate(DRAFT)

    async def scenario(b: Bench) -> None:
        spec = await in_db(on, lambda db: service.request_draft(db, OWNER, request, settings=on))
        assert await b.next() == {"type": "task_spec", "spec_id": spec.spec_id, "status": "queued"}
        payload = {"spec_id": spec.spec_id, "title": "t", "brief": "b"}
        await in_db(on, lambda db: handlers[service.GENERATE_JOB](job_context(db, payload, on)))
        assert [await b.next(), await b.next()] == [
            {"type": "task_spec", "spec_id": spec.spec_id, "status": "running"},
            {"type": "task_spec", "spec_id": spec.spec_id, "status": "done"},
        ]

    run(on, scenario)


# --- invariants under concurrency ---------------------------------------------------------


def test_two_concurrent_generations_of_one_task_leave_one_open(
    on: Settings, panel: TestClient
) -> None:
    task_id = create_task(panel)["task_id"]

    async def request(db: AsyncSession) -> Any:
        return await service.request_generation(
            db, OWNER, task_id, model="test-orchestrator", replace_edits=False, settings=on
        )

    async def race() -> list[Any]:
        # return_exceptions: the loser's Conflict is the result to look at.
        return await asyncio.gather(*(in_db(on, request) for _ in range(4)), return_exceptions=True)

    results = asyncio.run(race())

    refused = [r for r in results if isinstance(r, Conflict)]
    assert len(results) - len(refused) == 1
    assert {r.code for r in refused} == {"spec_generating"}
    assert len(fetch(on, "SELECT spec_id FROM task_specs WHERE task_id = :t", t=task_id)) == 1


def test_a_generation_requested_while_its_task_is_deleted_is_a_404_not_a_500(
    on: Settings, panel: TestClient
) -> None:
    task_id = create_task(panel)["task_id"]

    async def request(db: AsyncSession) -> Any:
        return await service.request_generation(
            db, OWNER, task_id, model="test-orchestrator", replace_edits=False, settings=on
        )

    raised = race_a_delete(on, task_id, request)

    assert isinstance(raised, NotFound), raised
    assert fetch(on, "SELECT spec_id FROM task_specs") == []


@pytest.mark.parametrize("second", ["open", "current"])
def test_the_database_holds_one_open_and_one_current_spec_per_task(
    on: Settings, panel: TestClient, second: str
) -> None:
    task_id = create_task(panel)["task_id"]
    status, current = ("queued", "false") if second == "open" else ("done", "true")

    async def insert_two(db: AsyncSession) -> None:
        for spec_id in ("s1", "s2"):
            await db.execute(
                text(
                    "INSERT INTO task_specs (spec_id, task_id, is_current, status, model, "
                    "inputs_sha, created_at, created_by_kind, created_by_id) VALUES "
                    f"(:id, :task, {current}, :status, 'm', 'sha', now(), 'human', 'owner')"
                ),
                {"id": spec_id, "task": task_id, "status": status},
            )

    with pytest.raises(IntegrityError):
        run_db(on, insert_two)


# --- who may write ------------------------------------------------------------------------

NOT_THE_OPERATOR = [
    session_principal(),
    Principal(kind="machine", id="m1", machine_id="m1", machine_name="mac-mini"),
    Principal(kind="orchestrator", id="chat"),
]


@pytest.mark.parametrize("actor", NOT_THE_OPERATOR, ids=lambda p: p.kind)
def test_only_the_operator_writes_a_spec(
    on: Settings, panel: TestClient, monkeypatch: pytest.MonkeyPatch, actor: Principal
) -> None:
    answering(monkeypatch)
    task_id = create_task(panel)["task_id"]
    spec_id = generate(panel, task_id)["spec_id"]
    run_job(on, spec_id)
    writes: list[Callable[[AsyncSession], Awaitable[Any]]] = [
        lambda db: service.request_draft(
            db, actor, DraftRequest.model_validate(DRAFT), settings=on
        ),
        lambda db: service.request_generation(
            db, actor, task_id, model="test-orchestrator", replace_edits=True, settings=on
        ),
        lambda db: service.edit_spec(
            db, actor, spec_id, SpecEdit.model_validate(CONTENT.model_dump(exclude={"sources"}))
        ),
        lambda db: service.delete_task_spec(db, actor, task_id),
    ]

    for write in writes:
        with pytest.raises(Forbidden):
            run_db(on, write)
