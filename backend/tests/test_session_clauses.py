"""The SQL spellings of "stale" and "alerting" agree with ``domain.status``
row for row (audit lesson 63): the board's counts use the clauses, every
summary uses the Python predicates."""

from datetime import datetime, timedelta
from itertools import product

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.domain.status import SessionStatus, StaleThresholds, is_alerting, is_stale
from beacon.models import AgentAction, AgentSession, Machine, Project
from beacon.sessions.clauses import alerting_clause, stale_clause
from tests.board_helpers import add_project, now, run_db

PROJECT_THRESHOLD_SECONDS = 300
AGES = [timedelta(0), timedelta(minutes=4), timedelta(minutes=6), timedelta(hours=1)]
# How long before the last event (a reminder, say) the session last said something new.
NEWS = timedelta(seconds=90)
# None: never acknowledged; else how long before the last event (negative: after it). Before the
# news, between the news and the last event, and after both.
ACKS: list[timedelta | None] = [
    None,
    timedelta(minutes=2),
    timedelta(minutes=1),
    -timedelta(minutes=1),
]
PROJECTS = [None, "plain", "short"]


@pytest.mark.parametrize("default_minutes", [1, 5, 15])
def test_clauses_agree_with_the_predicates(settings: Settings, default_minutes: int) -> None:
    add_project(settings, "plain", "plain")
    add_project(settings, "short", "short", stale_after_seconds=PROJECT_THRESHOLD_SECONDS)
    default = timedelta(minutes=default_minutes)
    at = now()
    cases = list(product(SessionStatus, AGES, ACKS, PROJECTS, [False, True]))

    async def go(db: AsyncSession) -> list[tuple[AgentSession, bool, bool]]:
        db.add(Machine(machine_id="m1", name="mac-mini", token_hash="h", enrolled_at=at))
        await db.flush()
        for index, (status, age, ack, project_id, started) in enumerate(cases):
            seen = at - age
            if started:
                db.add(
                    AgentAction(
                        action_id=f"a{index}",
                        machine_id="m1",
                        kind="start_session",
                        params={},
                        params_digest="d",
                        session_id=f"s{index}",
                        actor_kind="human",
                        actor_id="owner",
                        state="succeeded",
                        created_at=at,
                        expires_at=at + timedelta(minutes=1),
                    )
                )
            db.add(
                AgentSession(
                    session_id=f"s{index}",
                    machine="mac-mini",
                    tool="claude-code",
                    status=status,
                    first_seen_at=seen,
                    last_event_at=seen,
                    last_event_received_at=seen,
                    news_at=seen - NEWS,
                    acked_at=None if ack is None else seen - ack,
                    project_id=project_id,
                )
            )
        await db.flush()
        rows = await db.execute(
            select(AgentSession, stale_clause(at, default), alerting_clause()).outerjoin(
                Project, Project.project_id == AgentSession.project_id
            )
        )
        return [(row, bool(stale), bool(alerting)) for row, stale, alerting in rows]

    found = run_db(settings, go)
    assert len(found) == len(cases)
    thresholds = StaleThresholds(default, {"short": PROJECT_THRESHOLD_SECONDS})
    for row, stale, alerting in found:
        expected_stale = is_stale(
            row.status,
            row.last_event_received_at,
            at,
            thresholds.for_project(row.project_id),
        )
        assert stale is expected_stale, row.session_id
        started = cases[int(row.session_id[1:])][-1]
        expected_alerting = is_alerting(
            row.status, row.news_at, row.acked_at, started_by_beacon=started
        )
        assert alerting is expected_alerting, row.session_id


def test_the_cases_cover_both_answers() -> None:
    """A guard: the ages straddle both thresholds, so neither answer is constant."""
    at = datetime(2026, 1, 1)
    for threshold in (timedelta(minutes=5), timedelta(minutes=1)):
        answers = {is_stale(SessionStatus.WORKING, at - age, at, threshold) for age in AGES}
        assert answers == {True, False}
