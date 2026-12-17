"""``POST /api/projects/{slug}/sessions``: starting a session from a project
in the panel, through the machine's agent."""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents import protocol as proto
from beacon.config import Settings
from beacon.ids import new_id
from beacon.main import create_app
from beacon.models import AgentConnection, Machine
from tests.board_helpers import add_project, add_session, fetch, now, run_db
from tests.conftest import PASSWORD, enroll_machine

CLAUDE_ONLY = {"headless": True, "interactive": True, "resume": True, "tmux": "3.5a"}
WITH_OMP = {**CLAUDE_ONLY, "omp": "14.5.0"}
HEADLESS_ONLY = {"headless": True, "interactive": False, "resume": True}


@pytest.fixture
def panel(settings: Settings) -> Iterator[TestClient]:
    """A logged-in panel client on a Beacon that accepts agents."""
    with TestClient(create_app(settings.model_copy(update={"agent_enabled": True}))) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield client


def add_agent(
    settings: Settings,
    name: str = "mac-mini",
    capabilities: dict[str, Any] = WITH_OMP,
    *,
    connected: bool = True,
) -> None:
    async def go(db: AsyncSession) -> None:
        machine_id, at = new_id(), now()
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
                    agent_version="2.0.0",
                    protocol_version=1,
                    platform="linux",
                    capabilities=capabilities,
                )
            )

    run_db(settings, go)


def project_with_folder(settings: Settings) -> None:
    add_project(settings)
    add_session(settings, "old", project_id="p1", cwd="/srv/old", seen_ago=timedelta(hours=2))
    add_session(settings, "new", project_id="p1", cwd="/srv/app", seen_ago=timedelta(hours=1))
    # Newer, but without a folder, in another project, or on another machine.
    add_session(settings, "bare", project_id="p1")
    add_session(settings, "else", cwd="/srv/elsewhere")
    add_session(settings, "other-machine", machine="studio", project_id="p1", cwd="/Users/me/x")


def actions(settings: Settings) -> list[Any]:
    return fetch(
        settings,
        "SELECT kind, params, actor_kind, actor_id, state FROM agent_actions ORDER BY created_at",
    )


def start(panel: TestClient, slug: str = "demo", **body: Any) -> Any:
    return panel.post(f"/api/projects/{slug}/sessions", json={"machine": "mac-mini", **body})


def test_omp_starts_interactively_in_the_projects_latest_folder(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings)
    project_with_folder(settings)

    response = start(panel, tool="omp", prompt="Fix the build", model="gpt-5")

    assert response.status_code == 202, response.text
    out = response.json()
    assert (out["kind"], out["state"], out["actor_kind"]) == ("start_session", "queued", "human")
    expected = {
        "mode": "interactive",
        "cwd": "/srv/app",
        "tool": "omp",
        "prompt": "Fix the build",
        "model": "gpt-5",
        "permission_mode": "default",
        "allowed_tools": [],
    }
    assert out["params"] == expected
    [row] = actions(settings)
    assert row.params == expected and row.actor_kind == "human"
    # The row is the one the machine's action list shows.
    machine_id = panel.get("/api/machines").json()[0]["machine_id"]
    listed = panel.get(f"/api/machines/{machine_id}/agent/actions").json()
    assert [a["action_id"] for a in listed] == [out["action_id"]]


def test_claude_is_the_default_and_keeps_its_old_params(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings, capabilities=CLAUDE_ONLY)
    project_with_folder(settings)

    response = start(panel, prompt="Run the tests")

    assert response.status_code == 202, response.text
    # No `tool` key: an agent that predates omp refuses parameters it does not know.
    assert response.json()["params"] == {
        "mode": "interactive",
        "cwd": "/srv/app",
        "prompt": "Run the tests",
        "permission_mode": "default",
        "allowed_tools": [],
    }


def test_claude_without_a_terminal_runs_a_prompt_headless(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings, capabilities=HEADLESS_ONLY)
    project_with_folder(settings)

    response = start(panel, prompt="Go")
    assert response.status_code == 202
    assert response.json()["params"]["mode"] == "headless"

    response = start(panel)  # nothing to run headless
    assert response.status_code == 422
    assert "write one" in response.json()["detail"]
    assert len(actions(settings)) == 1


def test_omp_needs_an_agent_that_has_it(panel: TestClient, settings: Settings) -> None:
    add_agent(settings, capabilities=CLAUDE_ONLY)
    project_with_folder(settings)

    response = start(panel, tool="omp")

    assert response.status_code == 409
    assert "omp" in response.json()["detail"]
    assert actions(settings) == []


def test_omp_is_never_headless_even_where_there_is_no_terminal(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings, capabilities={**HEADLESS_ONLY, "omp": "14.5.0"})
    project_with_folder(settings)

    response = start(panel, tool="omp", prompt="Go")

    assert response.status_code == 409  # interactive is what it needs, and the agent has none
    assert actions(settings) == []


def test_unknown_project_and_machine_are_404(panel: TestClient, settings: Settings) -> None:
    add_agent(settings)
    project_with_folder(settings)

    assert start(panel, slug="nope").status_code == 404
    assert start(panel, machine="ghost").status_code == 404
    assert actions(settings) == []


def test_the_project_needs_a_known_folder_on_that_machine(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings)
    add_project(settings)
    add_session(settings, "s", project_id="p1", machine="studio", cwd="/Users/me/x")

    response = start(panel, tool="omp")

    assert response.status_code == 409
    assert "no folder known" in response.json()["detail"]


def test_a_client_cannot_choose_the_folder_or_other_params(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings)
    project_with_folder(settings)

    for extra in ({"cwd": "/etc"}, {"permission_mode": "plan"}, {"allowed_tools": ["Bash"]}):
        assert start(panel, tool="omp", **extra).status_code == 422
    assert actions(settings) == []


def test_it_refuses_without_a_connected_agent_or_with_agents_off(
    panel: TestClient, settings: Settings
) -> None:
    add_agent(settings, connected=False)
    project_with_folder(settings)
    response = start(panel, tool="omp")
    assert response.status_code == 409
    assert "no agent connected" in response.json()["detail"]

    # A Beacon with agents off (the default) refuses the same way as dispatch does.
    with TestClient(create_app(settings)) as off:
        off.post("/api/auth/login", json={"password": PASSWORD})
        response = off.post("/api/projects/demo/sessions", json={"machine": "mac-mini"})
    assert response.status_code == 409
    assert "BEACON_AGENT_ENABLED" in response.json()["detail"]
    assert actions(settings) == []


def test_only_a_logged_in_human_may_start_a_session(panel: TestClient, settings: Settings) -> None:
    add_agent(settings)
    project_with_folder(settings)
    token = enroll_machine(panel, "other")
    body = {"machine": "mac-mini", "tool": "omp"}
    machine = {"Authorization": f"Bearer {token}"}
    panel.cookies.clear()  # no panel login from here on

    assert panel.post("/api/projects/demo/sessions", json=body).status_code == 401
    # A machine's token is not a panel login.
    response = panel.post("/api/projects/demo/sessions", json=body, headers=machine)
    assert response.status_code == 401
    assert actions(settings) == []


def test_dispatch_is_audited(panel: TestClient, settings: Settings) -> None:
    add_agent(settings)
    project_with_folder(settings)
    start(panel, tool="omp", prompt="secret prompt")

    entries = [e for e in panel.get("/api/audit").json() if e["action"] == "agent.dispatch"]
    assert len(entries) == 1
    assert entries[0]["actor_kind"] == "human"
    assert "secret prompt" not in str(entries[0]["detail"])


def test_omp_params_are_checked_like_the_agent_checks_them() -> None:
    base = {"mode": "interactive", "cwd": "/srv/app", "tool": "omp"}
    assert proto.StartSessionParams.model_validate(base).tool == "omp"
    for bad in (
        {**base, "mode": "headless", "prompt": "x"},
        {**base, "permission_mode": "plan"},
        {**base, "allowed_tools": ["Read"]},
        {**base, "tool": "vim"},
    ):
        with pytest.raises(ValueError):
            proto.StartSessionParams.model_validate(bad)
