"""Archiving sessions: by hand and by the archive sweep, what leaves the lists and counts,
the lease it gives back, the stop or kill sent to its machine, and the event that brings
it back."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents.linking import tmux_session
from beacon.auth.principals import OWNER
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.domain.tasks import TaskStatus
from beacon.errors import Conflict
from beacon.ids import new_id
from beacon.models import AgentAction, AgentConnection, Machine
from beacon.sessions.service import Archived, Closed, archive_session, close_session
from beacon.sessions.sweep import ArchiveReport, sweep_sessions
from beacon.worker.registry import handlers, schedule
from tests.board_helpers import (
    add_project,
    add_session,
    assign,
    create,
    fetch,
    now,
    run_db,
    task_row,
)
from tests.conftest import post_event

SESSION = "3f0c2a8e-5b7d-4c1e-9a6f-0d1e2f3a4b5c"
KILLER = {"headless": True, "interactive": True, "resume": True, "kill_session": True}
OLD_AGENT = {"headless": True, "interactive": True, "resume": True}


@pytest.fixture
def agent_on(settings: Settings) -> Settings:
    return settings.model_copy(update={"agent_enabled": True})


def add_agent(
    settings: Settings,
    name: str = "mac-mini",
    *,
    connected: bool = True,
    capabilities: dict[str, Any] = KILLER,
) -> str:
    """An enrolled machine with its agent switched on (and connected)."""
    machine_id = new_id()

    async def go(db: AsyncSession) -> None:
        at = now()
        db.add(
            Machine(
                machine_id=machine_id,
                name=name,
                token_hash=f"test-{machine_id}",
                enrolled_at=at,
                agent_enabled=True,
            )
        )
        await db.flush()
        if connected:
            db.add(
                AgentConnection(
                    machine_id=machine_id,
                    conn_id="c-1",
                    connected_at=at,
                    last_heartbeat_at=at,
                    agent_version="0.1.0",
                    protocol_version=1,
                    platform="linux",
                    capabilities=capabilities,
                )
            )

    run_db(settings, go)
    return machine_id


def started_by_beacon(
    settings: Settings,
    machine_id: str,
    session_id: str = SESSION,
    result: dict[str, Any] | None = None,
) -> None:
    async def go(db: AsyncSession) -> None:
        at = now()
        db.add(
            AgentAction(
                action_id=new_id(),
                machine_id=machine_id,
                kind="start_session",
                params={"mode": "interactive", "cwd": "/w"},
                params_digest="d",
                session_id=session_id,
                actor_kind="human",
                actor_id="owner",
                state="succeeded",
                result=result,
                created_at=at,
                expires_at=at + timedelta(seconds=60),
            )
        )

    run_db(settings, go)


def where_it_runs(settings: Settings, *, pid: int | None, tmux_target: str | None) -> None:
    async def go(db: AsyncSession) -> None:
        await db.execute(
            text("UPDATE sessions SET pid = :pid, tmux_target = :target"),
            {"pid": pid, "target": tmux_target},
        )

    run_db(settings, go)


def archive(settings: Settings, session_id: str = SESSION) -> Archived:
    async def go(db: AsyncSession) -> Archived:
        return await archive_session(db, OWNER, session_id, settings)

    return run_db(settings, go)


def close(settings: Settings, session_id: str = SESSION) -> Closed:
    async def go(db: AsyncSession) -> Closed:
        return await close_session(db, OWNER, session_id, settings)

    return run_db(settings, go)


def actions(settings: Settings) -> list[Any]:
    return fetch(settings, "SELECT kind, params FROM agent_actions WHERE kind <> 'start_session'")


# --- the panel ---------------------------------------------------------------------------


def test_archive_hides_the_session_from_the_list_and_counts(user_client: TestClient) -> None:
    post_event(user_client, session_id="keep")
    post_event(user_client, session_id="old")

    response = user_client.post("/api/sessions/old/archive")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session"]["archived_at"] is not None
    assert body["session"]["archived_by"] == "owner"
    # mac-mini reports on the shared secret: no enrolled machine, no agent to ask.
    assert (body["kill"], body["action_id"]) == ("not_found", None)

    assert [s["session_id"] for s in user_client.get("/api/sessions").json()] == ["keep"]
    archived = user_client.get("/api/sessions", params={"archived": "true"}).json()
    assert [s["session_id"] for s in archived] == ["old"]
    stats = user_client.get("/api/sessions/stats").json()
    assert stats["by_status"]["working"] == 1
    # The page still opens.
    assert user_client.get("/api/sessions/old").json()["archived_at"] is not None

    again = user_client.post("/api/sessions/old/archive").json()
    assert again["kill"] is None


def test_unarchive_brings_it_back(user_client: TestClient) -> None:
    post_event(user_client)
    user_client.post("/api/sessions/session-1/archive")
    response = user_client.post("/api/sessions/session-1/unarchive")
    assert response.status_code == 200
    assert response.json()["archived_at"] is None
    assert [s["session_id"] for s in user_client.get("/api/sessions").json()] == ["session-1"]


def test_archive_needs_a_known_session_and_a_login(
    user_client: TestClient, client: TestClient
) -> None:
    assert user_client.post("/api/sessions/nope/archive").status_code == 404
    assert user_client.post("/api/sessions/nope/unarchive").status_code == 404
    user_client.post("/api/auth/logout")
    assert client.post("/api/sessions/nope/archive").status_code == 401


def test_the_end_of_an_archived_session_keeps_it_archived(user_client: TestClient) -> None:
    post_event(user_client)
    user_client.post("/api/sessions/session-1/archive")
    # What the kill that archiving sent makes the session report on its way out.
    post_event(user_client, hook_event_name="SessionEnd", status="done")
    assert user_client.get("/api/sessions/session-1").json()["archived_at"] is not None


def test_an_old_event_arriving_late_keeps_it_archived(user_client: TestClient) -> None:
    post_event(user_client)
    user_client.post("/api/sessions/session-1/archive")
    late = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    post_event(user_client, hook_event_name="PreToolUse", timestamp=late)
    assert user_client.get("/api/sessions/session-1").json()["archived_at"] is not None


def test_a_new_event_unarchives_the_session(user_client: TestClient, settings: Settings) -> None:
    post_event(user_client)
    user_client.post("/api/sessions/session-1/archive")
    post_event(user_client, hook_event_name="UserPromptSubmit", message="back again")
    session = user_client.get("/api/sessions/session-1").json()
    assert (session["archived_at"], session["archived_by"]) == (None, None)
    assert [s["session_id"] for s in user_client.get("/api/sessions").json()] == ["session-1"]


def test_ingest_keeps_where_the_session_runs(user_client: TestClient, settings: Settings) -> None:
    post_event(user_client, pid=4242, tmux={"target": "%3", "capture": "$ claude"})
    # An event without them (a hook outside tmux, an older reporter) keeps what is known.
    post_event(user_client)
    [row] = fetch(settings, "SELECT pid, tmux_target FROM sessions")
    assert (row.pid, row.tmux_target) == (4242, "%3")


# --- the lease ---------------------------------------------------------------------------


def test_archive_gives_the_task_back_and_refuses_new_ones(settings: Settings) -> None:
    add_session(settings, SESSION)
    task_id = create(settings)
    assign(settings, task_id, SESSION)

    archive(settings)

    assert task_row(settings, task_id).status is TaskStatus.QUEUED
    [assignment] = fetch(settings, "SELECT outcome, released_at FROM assignments")
    assert assignment.outcome == "session_ended"
    with pytest.raises(Conflict, match="archived"):
        assign(settings, task_id, SESSION)


# --- ending it on its machine -------------------------------------------------------------


def test_a_session_beacon_started_is_stopped(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id)

    archived = archive(agent_on)

    assert archived.kill == "sent"
    [action] = actions(agent_on)
    assert action.kind == "stop_session"
    assert action.params["session_id"] == SESSION


def test_a_session_a_human_started_is_killed_by_pane_and_pid(agent_on: Settings) -> None:
    add_agent(agent_on)
    add_session(agent_on, SESSION)
    where_it_runs(agent_on, pid=4242, tmux_target="%7")

    archived = archive(agent_on)

    assert archived.kill == "sent"
    [action] = actions(agent_on)
    assert action.kind == "kill_session"
    [seen] = fetch(agent_on, "SELECT last_event_received_at FROM sessions")
    started_before = action.params.pop("started_before")
    assert datetime.fromisoformat(started_before) == seen.last_event_received_at
    assert action.params == {"session_id": SESSION, "tmux_target": "%7", "pid": 4242, "grace_s": 10}
    [audit] = fetch(agent_on, "SELECT detail FROM audit WHERE action = 'session.archive'")
    assert audit.detail == "kill=sent machine=mac-mini"


@pytest.mark.parametrize(
    ("capabilities", "pid", "target"),
    [
        (OLD_AGENT, 4242, "%7"),  # an agent from before kill_session
        (KILLER, None, None),  # an older reporter: nothing to aim at
        (KILLER, None, "main:1"),  # not a pane id
    ],
)
def test_nothing_to_kill_with_is_unsupported(
    agent_on: Settings, capabilities: dict[str, Any], pid: int | None, target: str | None
) -> None:
    add_agent(agent_on, capabilities=capabilities)
    add_session(agent_on, SESSION)
    where_it_runs(agent_on, pid=pid, tmux_target=target)
    assert archive(agent_on).kill == "unsupported"
    assert actions(agent_on) == []


def test_an_offline_agent_still_archives(agent_on: Settings) -> None:
    add_agent(agent_on, connected=False)
    add_session(agent_on, SESSION)
    where_it_runs(agent_on, pid=4242, tmux_target=None)
    archived = archive(agent_on)
    assert archived.kill == "agent_offline"
    assert archived.row.archived_at is not None
    assert actions(agent_on) == []


def test_an_offline_agent_for_a_beacon_session_still_archives(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on, connected=False)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id)
    # dispatch() refuses (no agent connected): the refusal is reported, not raised.
    assert archive(agent_on).kill == "agent_offline"
    assert actions(agent_on) == []


def test_an_ended_session_is_not_stopped(agent_on: Settings) -> None:
    add_agent(agent_on)
    add_session(agent_on, SESSION, status=SessionStatus.DONE)
    where_it_runs(agent_on, pid=4242, tmux_target="%7")
    assert archive(agent_on).kill == "already_ended"
    assert actions(agent_on) == []


# --- attaching to it ------------------------------------------------------------------------


def terminal_of(settings: Settings) -> str | None:
    async def go(db: AsyncSession) -> str | None:
        return await tmux_session(db, SESSION)

    return run_db(settings, go)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"mode": "interactive", "tmux_session": "beacon-3f0c2a8e"}, "beacon-3f0c2a8e"),
        ({"mode": "headless"}, None),  # no terminal to attach to
        (None, None),
        # The agent's text ends up in a command a person pastes: only its own shape passes.
        ({"tmux_session": "beacon-3f0c2a8e; rm -rf ~"}, None),
        ({"tmux_session": "main"}, None),
    ],
)
def test_the_terminal_of_a_session_beacon_started(
    agent_on: Settings, result: dict[str, Any] | None, expected: str | None
) -> None:
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id, result=result)
    assert terminal_of(agent_on) == expected


def test_a_session_a_human_started_has_no_terminal_to_attach_to(agent_on: Settings) -> None:
    add_agent(agent_on)
    add_session(agent_on, SESSION)
    where_it_runs(agent_on, pid=4242, tmux_target="%7")
    assert terminal_of(agent_on) is None


# --- closing an archived session ----------------------------------------------------------


def test_closing_an_archived_beacon_session_stops_it_on_its_machine(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id)
    archive(agent_on)
    # Archiving sent its own stop; closing sends another, short one.
    assert [a.kind for a in actions(agent_on)] == ["stop_session"]

    closed = close(agent_on)

    assert closed.kill == "sent" and closed.action_id is not None
    stops = actions(agent_on)
    assert [a.kind for a in stops] == ["stop_session", "stop_session"]
    assert stops[-1].params == {"session_id": SESSION, "grace_s": 3}
    [audit] = fetch(agent_on, "SELECT detail FROM audit WHERE action = 'session.close'")
    assert audit.detail == "kill=sent machine=mac-mini"


def test_closing_is_sent_even_when_the_session_looks_ended(agent_on: Settings) -> None:
    # The agent may still run a session whose end Beacon never heard: it decides.
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION, status=SessionStatus.DONE)
    started_by_beacon(agent_on, machine_id)
    archive(agent_on)
    assert actions(agent_on) == []

    assert close(agent_on).kill == "sent"
    assert [a.kind for a in actions(agent_on)] == ["stop_session"]


def test_closing_needs_an_agent_that_is_connected(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on, connected=False)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id)
    archive(agent_on)
    assert close(agent_on).kill == "agent_offline"
    assert actions(agent_on) == []


def test_only_an_archived_session_can_be_closed(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION)
    started_by_beacon(agent_on, machine_id)
    with pytest.raises(Conflict, match="archive"):
        close(agent_on)
    assert actions(agent_on) == []


def test_a_session_a_human_started_cannot_be_closed(agent_on: Settings) -> None:
    add_agent(agent_on)
    add_session(agent_on, SESSION)
    where_it_runs(agent_on, pid=4242, tmux_target="%7")
    archive(agent_on)
    killed = len(actions(agent_on))
    with pytest.raises(Conflict, match="Beacon started"):
        close(agent_on)
    assert len(actions(agent_on)) == killed


def test_the_panel_answers_a_close(user_client: TestClient) -> None:
    post_event(user_client)
    assert user_client.post("/api/sessions/session-1/close").status_code == 409
    assert user_client.post("/api/sessions/nope/close").status_code == 404
    user_client.post("/api/sessions/session-1/archive")
    # Archived, but nothing Beacon started.
    assert user_client.post("/api/sessions/session-1/close").status_code == 409
    user_client.post("/api/auth/logout")
    assert user_client.post("/api/sessions/session-1/close").status_code == 401


# --- the sweep ------------------------------------------------------------------------------


def sweep(settings: Settings, at: datetime) -> ArchiveReport:
    async def go(db: AsyncSession) -> ArchiveReport:
        return await sweep_sessions(db, at, settings=settings)

    return run_db(settings, go)


def test_it_is_a_registered_periodic_job() -> None:
    assert "session_archive_sweep" in handlers
    assert schedule["session_archive_sweep"].every(Settings()) == 3600


def test_the_threshold_is_never_under_a_week() -> None:
    assert Settings().session_archive_after_days == 7
    with pytest.raises(ValidationError):
        Settings(session_archive_after_days=6)


def test_the_sweep_never_kills_a_session_a_human_started(agent_on: Settings) -> None:
    machine_id = add_agent(agent_on)
    add_session(agent_on, SESSION, seen_ago=timedelta(days=8))
    add_session(agent_on, "4a1d2b3c-5d6e-4f70-8a9b-0c1d2e3f4a5b", seen_ago=timedelta(days=8))
    where_it_runs(agent_on, pid=4242, tmux_target="%7")
    started_by_beacon(agent_on, machine_id)

    report = sweep(agent_on, now())

    assert sorted(report.archived) == sorted(
        [(SESSION, "sent"), ("4a1d2b3c-5d6e-4f70-8a9b-0c1d2e3f4a5b", "skipped")]
    )
    assert [a.kind for a in actions(agent_on)] == ["stop_session"]


def test_the_sweep_archives_sessions_silent_past_the_threshold(settings: Settings) -> None:
    add_project(settings)
    add_session(settings, "quiet", project_id="p1", seen_ago=timedelta(days=3))
    add_session(settings, "fresh", project_id="p1")
    start = now()

    assert sweep(settings, start + timedelta(days=4) - timedelta(minutes=1)).archived == []
    report = sweep(settings, start + timedelta(days=4, minutes=1))
    assert report.archived == [("quiet", "not_found")]
    rows = fetch(
        settings, "SELECT session_id, archived_by FROM sessions WHERE archived_at IS NOT NULL"
    )
    assert [(r.session_id, r.archived_by) for r in rows] == [("quiet", "system")]
    audit = fetch(settings, "SELECT actor_kind FROM audit WHERE action = 'session.archive'")
    assert [r.actor_kind for r in audit] == ["system"]
    # Archived sessions are not swept again.
    assert sweep(settings, start + timedelta(days=30)).archived == [("fresh", "not_found")]
