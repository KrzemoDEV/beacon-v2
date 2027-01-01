"""Sessions "started by Beacon": a join on the session id the agent chose, and only
for hooks from the machine the action went to (PLAN-009 step 6)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.models import AgentAction, Machine
from tests.conftest import enroll_machine, post_event

SESSION = "3f0c2a8e-5b7d-4c1e-9a6f-0d1e2f3a4b5c"


async def _seed(settings: Settings, machine_name: str, *, enrolled: bool = False) -> None:
    """A finished start_session action for SESSION on ``machine_name``: an already enrolled
    machine (``enrolled``) or one made here."""
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            now = datetime.now(UTC)
            if enrolled:
                machine_id = await db.scalar(
                    select(Machine.machine_id).where(Machine.name == machine_name)
                )
                assert machine_id is not None
            else:
                machine_id = "m1"
                db.add(
                    Machine(
                        machine_id=machine_id,
                        name=machine_name,
                        token_hash="x",
                        enrolled_at=now,
                        agent_enabled=True,
                    )
                )
                await db.flush()
            db.add(
                AgentAction(
                    action_id="9b1e4c2d-7a3f-4e8b-8c9d-0e1f2a3b4c5d",
                    machine_id=machine_id,
                    kind="start_session",
                    params={"mode": "headless", "cwd": "/w", "prompt": "x"},
                    params_digest="d",
                    session_id=SESSION,
                    actor_kind="human",
                    actor_id="owner",
                    state="succeeded",
                    created_at=now,
                    expires_at=now + timedelta(seconds=60),
                    result={"session_id": SESSION, "mode": "headless", "pid": 1},
                )
            )
            await db.commit()
    finally:
        await engine.dispose()


@pytest.mark.parametrize("hook", ["Stop", "StopFailure", "PermissionRequest"])
@pytest.mark.parametrize("acked", ["never", "before the end", "after the end"])
def test_the_end_of_a_session_beacon_started_needs_you_unless_its_alert_was_seen(
    user_client: TestClient, settings: Settings, hook: str, acked: str
) -> None:
    post_event(user_client, session_id=SESSION, hook_event_name=hook, message="Built.")
    seen = user_client.get(f"/api/sessions/{SESSION}").json()["last_event_received_at"]
    ack = {"seen_event_received_at": seen}
    if acked == "before the end":
        user_client.post(f"/api/sessions/{SESSION}/ack", json=ack)
    post_event(user_client, session_id=SESSION, hook_event_name="SessionEnd", message=None)
    asyncio.run(_seed(settings, "mac-mini"))
    if acked == "after the end":  # of what was on the screen before it
        user_client.post(f"/api/sessions/{SESSION}/ack", json=ack)

    session = user_client.get(f"/api/sessions/{SESSION}").json()
    needs_you = acked == "never"
    assert (session["status"], session["alerting"]) == ("done", needs_you)
    assert user_client.get("/api/sessions/stats").json()["alerting"] == int(needs_you)


def test_a_session_beacon_started_that_dies_after_a_seen_tool_failure_needs_you(
    user_client: TestClient, settings: Settings
) -> None:
    """A failed tool call does not end the turn, so this end is in the middle of its work."""
    post_event(user_client, session_id=SESSION, hook_event_name="PostToolUseFailure", message="x")
    seen = user_client.get(f"/api/sessions/{SESSION}").json()["last_event_received_at"]
    user_client.post(f"/api/sessions/{SESSION}/ack", json={"seen_event_received_at": seen})
    post_event(user_client, session_id=SESSION, hook_event_name="SessionEnd", message=None)
    asyncio.run(_seed(settings, "mac-mini"))

    session = user_client.get(f"/api/sessions/{SESSION}").json()
    assert (session["status"], session["alerting"]) == ("done", True)


@pytest.mark.parametrize("works", [False, True])
def test_a_session_resumed_after_an_ack_needs_you_only_if_it_worked(
    user_client: TestClient, settings: Settings, works: bool
) -> None:
    post_event(user_client, session_id=SESSION, hook_event_name="Stop", message="Built.")
    seen = user_client.get(f"/api/sessions/{SESSION}").json()["last_event_received_at"]
    user_client.post(f"/api/sessions/{SESSION}/ack", json={"seen_event_received_at": seen})

    hooks = ["SessionEnd", "SessionStart", *(["UserPromptSubmit"] if works else []), "SessionEnd"]
    for hook in hooks:
        post_event(user_client, session_id=SESSION, hook_event_name=hook, message=None)
    asyncio.run(_seed(settings, "mac-mini"))

    session = user_client.get(f"/api/sessions/{SESSION}").json()
    assert (session["status"], session["alerting"]) == ("done", works)


def test_a_session_from_the_agents_machine_is_started_by_beacon(
    user_client: TestClient, settings: Settings
) -> None:
    # post_event reports with the enrolled machine's own token (the shared secret may not
    # speak for an enrolled name).
    enroll_machine(user_client, "studio")
    asyncio.run(_seed(settings, "studio", enrolled=True))
    post_event(user_client, machine="studio", session_id=SESSION, hook_event_name="SessionStart")
    post_event(user_client, machine="studio", session_id="human-session")
    sessions = {s["session_id"]: s for s in user_client.get("/api/sessions").json()}
    assert sessions[SESSION]["started_by_beacon"] is True
    assert sessions["human-session"]["started_by_beacon"] is False
    detail = user_client.get(f"/api/sessions/{SESSION}").json()
    assert detail["started_by_beacon"] is True


def test_the_same_id_from_another_machine_is_not_linked(
    user_client: TestClient, settings: Settings
) -> None:
    asyncio.run(_seed(settings, "studio"))
    post_event(user_client, machine="laptop", session_id=SESSION)
    session = user_client.get(f"/api/sessions/{SESSION}").json()
    assert session["machine"] == "laptop" and session["started_by_beacon"] is False
