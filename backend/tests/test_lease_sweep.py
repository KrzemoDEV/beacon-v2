"""The lease sweep (board/sweep.py), with an injected ``now``."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import ORCHESTRATOR
from beacon.board import leases
from beacon.board.sweep import SweepReport, sweep_leases
from beacon.config import Settings
from beacon.domain.status import TOOL_CALL_MAX, SessionStatus, is_stale, quiet_deadline
from beacon.domain.tasks import TaskStatus
from beacon.errors import Conflict
from beacon.worker.registry import handlers, schedule
from tests.board_helpers import (
    add_project,
    add_session,
    assign,
    create,
    fetch,
    in_db,
    now,
    run_db,
    task_row,
)

STALE = timedelta(seconds=900)


def sweep(settings: Settings, at: datetime) -> SweepReport:
    async def go(db: AsyncSession) -> SweepReport:
        return await sweep_leases(db, at, settings=settings)

    return run_db(settings, go)


def outcomes(settings: Settings) -> list[Any]:
    return [r.outcome for r in fetch(settings, "SELECT outcome FROM assignments")]


def _on(settings: Settings) -> Settings:
    return settings.model_copy(update={"directives_enabled": True, "permissions_enabled": True})


def test_it_is_a_registered_periodic_job() -> None:
    assert "lease_sweep" in handlers
    assert schedule["lease_sweep"].every(Settings()) == 60


def test_a_fresh_claim_on_an_idle_session_waits_for_stale_after(settings: Settings) -> None:
    add_session(settings, status=SessionStatus.IDLE)
    task_id = create(settings)
    assign(settings, task_id)
    start = now()
    assert sweep(settings, start + STALE - timedelta(seconds=5)).released == []
    report = sweep(settings, start + STALE + timedelta(seconds=5))
    assert report.released == [(task_id, "lease_expired", "queued")]
    task = task_row(settings, task_id)
    assert (task.status, task.attempts) == (TaskStatus.QUEUED, 1)
    audit = fetch(settings, "SELECT actor_kind FROM audit WHERE action = 'task.sweep'")
    assert [r.actor_kind for r in audit] == ["system"]


def test_the_operator_may_assign_to_a_stale_session_and_the_lease_gets_a_full_window(
    settings: Settings,
) -> None:
    add_session(settings, status=SessionStatus.IDLE, seen_ago=timedelta(hours=3))
    task_id = create(settings)
    assign(settings, task_id)  # as the operator: no refusal for a quiet session
    start = now()
    assert sweep(settings, start + STALE - timedelta(seconds=5)).released == []
    report = sweep(settings, start + STALE + timedelta(seconds=5))
    assert report.released == [(task_id, "lease_expired", "queued")]


def test_the_orchestrator_may_not_assign_to_a_stale_session(settings: Settings) -> None:
    add_session(settings, status=SessionStatus.IDLE, seen_ago=timedelta(hours=3))
    task_id = create(settings)

    async def go(db: AsyncSession) -> None:
        await leases.assign_task(db, ORCHESTRATOR, task_id, "s1", settings=settings)

    with pytest.raises(Conflict, match="stale"):
        run_db(settings, go)
    assert task_row(settings, task_id).status is TaskStatus.QUEUED


def test_an_ended_session_is_refused_even_to_the_operator(settings: Settings) -> None:
    add_session(settings, status=SessionStatus.DONE)
    task_id = create(settings)
    with pytest.raises(Conflict, match="ended"):
        assign(settings, task_id)


def test_a_working_session_is_never_swept(settings: Settings) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)
    for hours in range(1, 4):
        later = now() + timedelta(hours=hours)

        async def report_in(db: AsyncSession, at: datetime = later) -> None:
            await db.execute(text("UPDATE sessions SET last_event_received_at = :at"), {"at": at})

        run_db(settings, report_in)
        assert sweep(settings, later + timedelta(minutes=10)).released == []
    assert task_row(settings, task_id).status is TaskStatus.ASSIGNED


def test_an_ended_session_releases_at_once(settings: Settings) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)

    async def end(db: AsyncSession) -> None:
        await db.execute(text("UPDATE sessions SET status = 'done'"))

    run_db(settings, end)
    assert sweep(settings, now()).released == [(task_id, "session_ended", "queued")]


def test_an_undelivered_brief_refunds_the_attempt(settings: Settings) -> None:
    on = _on(settings)
    add_session(on, status=SessionStatus.IDLE)
    task_id = create(on, permitted_tools=["Bash"])
    assign(on, task_id)
    report = sweep(on, now() + STALE + timedelta(seconds=5))
    assert report.released == [(task_id, "undelivered", "queued")]
    assert task_row(on, task_id).attempts == 0
    # Everything that hung off the lease is gone.
    assert fetch(on, "SELECT count(*) FROM tool_grants WHERE revoked_at IS NULL")[0][0] == 0
    pending = "SELECT count(*) FROM directives WHERE delivered_at IS NULL AND cancelled_at IS NULL"
    assert fetch(on, pending)[0][0] == 0


def test_an_expired_brief_releases_even_a_busy_session(settings: Settings) -> None:
    """A session that keeps reporting but never reaches a hook that can
    carry the brief would otherwise hold the task forever."""
    on = _on(settings)
    add_session(on)
    task_id = create(on)
    assign(on, task_id)

    async def expire(db: AsyncSession) -> None:
        await db.execute(text("UPDATE directives SET expires_at = now() - interval '1 second'"))

    run_db(on, expire)
    assert sweep(on, now()).released == [(task_id, "undelivered", "queued")]


def test_the_last_attempt_fails_the_task(settings: Settings) -> None:
    add_session(settings, status=SessionStatus.IDLE)
    task_id = create(settings, max_attempts=1)
    assign(settings, task_id)
    report = sweep(settings, now() + STALE + timedelta(seconds=5))
    assert report.released == [(task_id, "lease_expired", "failed")]


def test_a_delivered_brief_is_withdrawn_when_the_lease_expires(settings: Settings) -> None:
    on = _on(settings)
    add_session(on, status=SessionStatus.IDLE)
    task_id = create(on)
    assign(on, task_id)

    async def deliver(db: AsyncSession) -> None:
        await db.execute(text("UPDATE assignments SET delivered_at = now()"))
        await db.execute(text("UPDATE directives SET delivered_at = now()"))

    run_db(on, deliver)
    sweep(on, now() + STALE + timedelta(seconds=5))
    assert outcomes(on) == ["lease_expired"]
    kinds = fetch(on, "SELECT kind FROM directives WHERE delivered_at IS NULL")
    assert [r.kind for r in kinds] == ["withdraw_task"]


def test_two_sweepers_in_parallel_release_once(settings: Settings) -> None:
    for n in range(5):
        add_session(settings, f"s{n}", status=SessionStatus.IDLE)
        assign(settings, create(settings, title=f"t{n}"), f"s{n}")
    later = now() + STALE + timedelta(seconds=5)

    async def both() -> list[SweepReport]:
        async def one() -> SweepReport:
            async def go(db: AsyncSession) -> SweepReport:
                return await sweep_leases(db, later, settings=settings)

            return await in_db(settings, go)

        return list(await asyncio.gather(one(), one()))

    reports = asyncio.run(both())
    assert sum(len(r.released) for r in reports) == 5
    assert outcomes(settings) == ["lease_expired"] * 5
    assert len(fetch(settings, "SELECT 1 FROM audit WHERE action = 'task.sweep'")) == 5


@pytest.mark.parametrize(
    "stale_after_seconds",
    [60, 3600],
    ids=["shorter-than-default", "longer-than-default"],
)
def test_the_sweep_uses_the_projects_threshold(
    settings: Settings, stale_after_seconds: int
) -> None:
    """The same threshold as the session's ``stale`` flag (the project's
    own), so the sweep never takes a task from a session the board shows as
    live, and does not wait for the server default either."""
    add_project(settings, stale_after_seconds=stale_after_seconds)
    add_session(settings, status=SessionStatus.IDLE, project_id="p1")
    task_id = create(settings, project_id="p1")
    assign(settings, task_id)
    start = now()
    threshold = timedelta(seconds=stale_after_seconds)

    early = sweep(settings, start + threshold - timedelta(seconds=5))
    due = sweep(settings, start + threshold + timedelta(seconds=5))

    assert early.released == []
    assert due.released == [(task_id, "lease_expired", "queued")]


def test_a_project_without_a_threshold_uses_the_default(settings: Settings) -> None:
    add_project(settings)
    add_session(settings, status=SessionStatus.IDLE, project_id="p1")
    task_id = create(settings, project_id="p1")
    assign(settings, task_id)
    start = now()

    early = sweep(settings, start + STALE - timedelta(seconds=5))
    due = sweep(settings, start + STALE + timedelta(seconds=5))

    assert early.released == []
    assert due.released == [(task_id, "lease_expired", "queued")]


def _tool_call_started(settings: Settings, at: datetime) -> None:
    async def go(db: AsyncSession) -> None:
        await db.execute(
            text("UPDATE sessions SET tool_call_since = :at, last_event_received_at = :at"),
            {"at": at},
        )

    run_db(settings, go)


def test_a_tool_call_in_flight_keeps_the_lease_past_stale_after(settings: Settings) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)
    started = now()
    _tool_call_started(settings, started)
    # Past stale_after, and past an hour: still the same running tool call.
    assert sweep(settings, started + STALE + timedelta(minutes=1)).released == []
    assert sweep(settings, started + timedelta(hours=2)).released == []
    # A crashed process never closes the call: the cap ends the benefit of the doubt.
    report = sweep(settings, started + TOOL_CALL_MAX + timedelta(minutes=1))
    assert report.released == [(task_id, "lease_expired", "queued")]


def test_a_session_without_a_tool_call_in_flight_is_released(settings: Settings) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)
    quiet_since = now()
    _tool_call_started(settings, quiet_since)

    async def call_ended(db: AsyncSession) -> None:
        await db.execute(text("UPDATE sessions SET tool_call_since = NULL"))

    run_db(settings, call_ended)
    report = sweep(settings, quiet_since + STALE + timedelta(minutes=1))
    assert report.released == [(task_id, "lease_expired", "queued")]


def test_a_session_that_ended_mid_tool_call_is_released_at_once(settings: Settings) -> None:
    add_session(settings)
    task_id = create(settings)
    assign(settings, task_id)
    started = now()
    _tool_call_started(settings, started)

    async def end(db: AsyncSession) -> None:
        await db.execute(text("UPDATE sessions SET status = 'done'"))

    run_db(settings, end)
    assert sweep(settings, started + timedelta(minutes=1)).released == [
        (task_id, "session_ended", "queued")
    ]


def test_the_stale_flag_and_the_lease_expiry_follow_the_same_deadline() -> None:
    last = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    for since in (None, last):
        deadline = quiet_deadline(last, STALE, since)
        assert deadline == leases.lease_expires_at(last, last, STALE, since)
        for at in (deadline - timedelta(seconds=1), deadline + timedelta(seconds=1)):
            assert is_stale(SessionStatus.WORKING, last, at, STALE, since) is (at > deadline)
    assert quiet_deadline(last, STALE, last) == last + TOOL_CALL_MAX
