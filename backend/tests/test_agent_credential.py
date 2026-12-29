"""The agent's own credential: apart from the reporter's token in both
directions, issued, replaced and revoked by a person only. Sockets are real."""

import asyncio
import json
import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect

from beacon.agents import credential_cli
from beacon.agents.gateway import AgentGateway
from beacon.config import Settings
from beacon.main import create_app
from tests.agent_helpers import (
    LiveServer,
    close_code,
    enroll,
    frame,
    hello_data,
    live_server,
    open_agent,
)
from tests.board_helpers import fetch
from tests.conftest import enroll_machine, issue_agent_credential
from tests.test_agent_gateway import _status_of_upgrade

AGENT = Path(__file__).parents[2] / "agent"


@pytest.fixture
def server(settings: Settings) -> Iterator[LiveServer]:
    with live_server(settings.model_copy(update={"agent_enabled": True})) as running:
        yield running


def _enroll_both(client: httpx.Client, name: str = "studio") -> tuple[str, str, str]:
    """An enrolled machine with its agent on: (machine_id, reporter token, agent token)."""
    invitation = client.post("/api/enrollments").json()["token"]
    body = client.post("/enroll", json={"token": invitation, "machine": name}).json()
    machine_id = body["machine_id"]
    client.patch(f"/api/machines/{machine_id}/agent", json={"enabled": True}).raise_for_status()
    issued = client.post(f"/api/machines/{machine_id}/agent/credential").json()
    return machine_id, body["token"], issued["token"]


def _reporter_status(server: LiveServer, token: str) -> int:
    return httpx.get(
        f"{server.url}/machine", headers={"Authorization": f"Bearer {token}"}
    ).status_code


def test_each_credential_opens_only_its_own_door(server: LiveServer) -> None:
    with server.client() as client:
        _, reporter, agent = _enroll_both(client)

    assert asyncio.run(_status_of_upgrade(server, agent)) == 101
    assert asyncio.run(_status_of_upgrade(server, reporter)) == 401
    assert _reporter_status(server, reporter) == 200
    assert _reporter_status(server, agent) == 401
    for path, method in (("bundle", "GET"), ("result", "POST")):
        url = f"{server.url}/api/agent/reviews/x/{path}"
        refused = httpx.request(method, url, headers={"Authorization": f"Bearer {reporter}"})
        assert refused.status_code == 401
        let_in = httpx.request(method, url, headers={"Authorization": f"Bearer {agent}"})
        assert let_in.status_code != 401


def test_the_reporters_token_opens_no_socket_before_a_credential_is_issued(
    server: LiveServer,
) -> None:
    """The cutover: an agent that ran on the reporter's token waits for its own."""
    with server.client() as client:
        invitation = client.post("/api/enrollments").json()["token"]
        body = client.post("/enroll", json={"token": invitation, "machine": "studio"}).json()
        client.patch(f"/api/machines/{body['machine_id']}/agent", json={"enabled": True})

    assert asyncio.run(_status_of_upgrade(server, body["token"])) == 401


def test_revoking_the_agents_credential_leaves_the_reporter_alone(server: LiveServer) -> None:
    with server.client() as client:
        machine_id, reporter, agent = _enroll_both(client)

    async def scenario() -> int | None:
        ws = await open_agent(server, agent)
        with server.client() as client:
            shown = client.delete(f"/api/machines/{machine_id}/agent/credential").json()
        assert shown["agent"]["credential_issued_at"] is None
        assert shown["agent"]["enabled"] is True  # the switch is another matter
        return await close_code(ws, seconds=2)

    assert asyncio.run(scenario()) == 4401
    assert asyncio.run(_status_of_upgrade(server, agent)) == 401
    assert _reporter_status(server, reporter) == 200


def test_a_new_reporter_token_leaves_the_agent_alone(server: LiveServer) -> None:
    """Enrolling the machine again revokes the old reporter token. The agent is
    hung up on without a refusal, and its credential works for the new machine."""
    with server.client() as client:
        _, old_reporter, agent = _enroll_both(client)

    async def scenario() -> tuple[int | None, str]:
        ws = await open_agent(server, agent)
        with server.client() as client:
            invitation = client.post("/api/enrollments").json()["token"]
            body = client.post("/enroll", json={"token": invitation, "machine": "studio"}).json()
        code = await close_code(ws, seconds=2)
        again = await open_agent(server, agent)
        with server.client() as client:
            states = {m["machine_id"]: m["agent"]["state"] for m in _machines(client)}
        assert states[body["machine_id"]] == "connected"
        await again.close()
        return code, body["token"]

    code, new_reporter = asyncio.run(scenario())
    assert code == 1001  # beacon-agent reconnects at once; after 4401 it waits 5 minutes
    assert _reporter_status(server, old_reporter) == 401
    assert _reporter_status(server, new_reporter) == 200


def _machines(client: httpx.Client) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = client.get("/api/machines").json()
    return rows


def test_a_machine_enrolled_again_while_its_agent_connects_is_not_a_refusal(
    server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The close notice can come before the socket is registered."""
    with server.client() as client:
        _, _, agent = _enroll_both(client)
    record = AgentGateway._record_connect

    async def enroll_meanwhile(self: AgentGateway, *args: object, **kwargs: object) -> None:
        def again() -> None:
            with server.client() as client:
                enroll_again(client)

        await record(self, *args, **kwargs)  # type: ignore[arg-type]
        self.registry._by_machine.clear()  # the notice finds no socket
        await asyncio.to_thread(again)

    monkeypatch.setattr(AgentGateway, "_record_connect", enroll_meanwhile)

    async def scenario() -> int | None:
        ws = await connect(server.ws_url, additional_headers={"Authorization": f"Bearer {agent}"})
        await ws.send(frame("hello", hello_data()))
        return await close_code(ws)

    assert asyncio.run(scenario()) == 1001


def enroll_again(client: httpx.Client, name: str = "studio") -> None:
    invitation = client.post("/api/enrollments").json()["token"]
    client.post("/enroll", json={"token": invitation, "machine": name}).raise_for_status()


def test_a_replaced_credential_stops_working_and_the_new_one_connects(server: LiveServer) -> None:
    with server.client() as client:
        machine_id, old = enroll(client)

    async def scenario() -> tuple[int | None, str]:
        ws = await open_agent(server, old)
        with server.client() as client:
            new = client.post(f"/api/machines/{machine_id}/agent/credential").json()["token"]
        return await close_code(ws, seconds=2), new

    code, new = asyncio.run(scenario())
    assert code == 4401
    assert asyncio.run(_status_of_upgrade(server, old)) == 401
    assert asyncio.run(_status_of_upgrade(server, new)) == 101


def test_revoking_the_machine_stops_both(server: LiveServer) -> None:
    with server.client() as client:
        machine_id, reporter, agent = _enroll_both(client)
        client.post(f"/api/machines/{machine_id}/revoke").raise_for_status()
        # A machine enrolled under the name of a revoked one starts afresh.
        enroll_again(client)
        live = next(m for m in client.get("/api/machines").json() if m["revoked_at"] is None)

    assert _reporter_status(server, reporter) == 401
    assert asyncio.run(_status_of_upgrade(server, agent)) == 401
    assert live["agent"]["enabled"] is False
    assert live["agent"]["credential_issued_at"] is None


def test_issuing_and_revoking_are_audited_without_the_secret(
    user_client: TestClient, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    enroll_machine(user_client)
    machine_id = user_client.get("/api/machines").json()[0]["machine_id"]
    url = f"/api/machines/{machine_id}/agent/credential"

    first = user_client.post(url)
    second = user_client.post(url)
    for _ in range(2):  # the second one finds nothing to revoke
        assert user_client.delete(url).status_code == 200

    assert first.status_code == second.status_code == 201
    tokens = [first.json()["token"], second.json()["token"]]
    assert tokens[0] != tokens[1] and all(t.startswith("ba_") for t in tokens)
    entries = [
        e
        for e in user_client.get("/api/audit").json()
        if e["action"].startswith("machine.agent_credential")
    ]
    assert [e["action"].rsplit("_", 1)[1] for e in entries] == ["revoke", "issue", "issue"]
    assert {e["actor_kind"] for e in entries} == {"human"}
    stored = str(fetch(settings, "SELECT * FROM machines")) + str(
        fetch(settings, "SELECT * FROM audit")
    )
    listed = user_client.get("/api/machines").text
    for token in tokens:
        assert token not in stored + listed + caplog.text


def test_only_the_panel_login_issues_one(user_client: TestClient) -> None:
    reporter = enroll_machine(user_client)
    machine_id = user_client.get("/api/machines").json()[0]["machine_id"]
    agent = issue_agent_credential(user_client, machine_id)
    assert user_client.post("/api/machines/nope/agent/credential").status_code == 404
    assert user_client.delete("/api/machines/nope/agent/credential").status_code == 404
    user_client.post(f"/api/machines/{machine_id}/revoke")
    url = f"/api/machines/{machine_id}/agent/credential"
    assert user_client.post(url).status_code == 409

    user_client.cookies.clear()
    for headers in ({}, *({"Authorization": f"Bearer {t}"} for t in (reporter, agent))):
        assert user_client.post(url, headers=headers).status_code == 401
        assert user_client.delete(url, headers=headers).status_code == 401


def test_the_operators_command_issues_and_revokes(
    user_client: TestClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    enroll_machine(user_client, "studio")
    monkeypatch.setattr(credential_cli, "get_settings", lambda: settings)

    assert asyncio.run(credential_cli.run("issue", "studio")) == 0
    token = capsys.readouterr().out.strip()  # nothing else on stdout: it can be piped
    assert token.startswith("ba_") and "\n" not in token
    on = settings.model_copy(update={"agent_enabled": True})
    with TestClient(create_app(on)) as client:
        reached = client.post(
            "/api/agent/reviews/x/result", headers={"Authorization": f"Bearer {token}"}
        )
        assert reached.status_code == 422  # let in; there is no body
        assert asyncio.run(credential_cli.run("revoke", "studio")) == 0
        refused = client.post(
            "/api/agent/reviews/x/result", headers={"Authorization": f"Bearer {token}"}
        )
        assert refused.status_code == 401
    assert asyncio.run(credential_cli.run("issue", "nope")) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="the agent's own suite covers Windows")
def test_the_real_agent_goes_on_with_a_new_credential_without_a_restart(
    server: LiveServer, tmp_path: Path
) -> None:
    with server.client() as client:
        machine_id, token = enroll(client)
    config = tmp_path / "config.toml"
    config.write_text(f'beacon_url = "{server.url}"\n')

    def beacon_agent(*args: str, stdin: str = "") -> None:
        subprocess.run(
            [sys.executable, "-m", "beacon_agent", "--config", str(config), *args],
            input=stdin,
            text=True,
            check=True,
            capture_output=True,
            env={"PYTHONPATH": str(AGENT / "src"), "HOME": str(tmp_path)},
        )

    async def until(state: str) -> None:
        async with asyncio.timeout(10):
            while True:
                path = tmp_path / "status.json"
                if path.exists() and json.loads(path.read_text())["state"] == state:
                    return
                await asyncio.sleep(0.05)

    async def scenario() -> None:
        await asyncio.to_thread(beacon_agent, "set-token", stdin=token + "\n")
        running = await asyncio.create_subprocess_exec(
            sys.executable,
            *("-m", "beacon_agent", "--config", str(config), "run"),
            env={"PYTHONPATH": str(AGENT / "src"), "HOME": str(tmp_path)},
        )
        try:
            await until("connected")
            with server.client() as client:
                new = client.post(f"/api/machines/{machine_id}/agent/credential").json()["token"]
            await until("waiting")
            await asyncio.to_thread(beacon_agent, "set-token", stdin=new + "\n")
            await until("connected")
            assert running.returncode is None
        finally:
            running.terminate()
            await running.wait()

    asyncio.run(scenario())


def test_the_retired_row_of_a_machine_enrolled_again_takes_no_change(
    user_client: TestClient,
) -> None:
    """The credential and the switch are on the new row: a success here would
    say that the agent was stopped while it goes on."""
    enroll_machine(user_client, "studio")
    old_id = user_client.get("/api/machines").json()[0]["machine_id"]
    issue_agent_credential(user_client, old_id)
    user_client.patch(f"/api/machines/{old_id}/agent", json={"enabled": True})
    enroll_machine(user_client, "studio")

    for method, path, body in (
        ("DELETE", "agent/credential", None),
        ("POST", "agent/credential", None),
        ("PATCH", "agent", {"enabled": False}),
        ("POST", "revoke", None),
    ):
        refused = user_client.request(method, f"/api/machines/{old_id}/{path}", json=body)
        assert (refused.status_code, "enrolled again" in refused.text) == (409, True), path

    live = user_client.get("/api/machines").json()[0]
    assert live["revoked_at"] is None and live["agent"]["enabled"] is True
    stopped = user_client.delete(f"/api/machines/{live['machine_id']}/agent/credential")
    assert stopped.json()["agent"]["credential_issued_at"] is None


def test_a_slow_hello_with_a_replaced_credential_does_not_push_out_the_new_agent(
    server: LiveServer,
) -> None:
    with server.client() as client:
        machine_id, old = enroll(client)

    async def scenario() -> tuple[int | None, str]:
        slow = await connect(server.ws_url, additional_headers={"Authorization": f"Bearer {old}"})
        with server.client() as client:
            new = client.post(f"/api/machines/{machine_id}/agent/credential").json()["token"]
        await asyncio.sleep(0.3)  # the close notice of the old credential has gone by
        current = await open_agent(server, new)
        await slow.send(frame("hello", hello_data()))
        code = await close_code(slow)
        with server.client() as client:
            state = _machines(client)[0]["agent"]["state"]  # type: ignore[index]
        await (await current.ping())  # still open
        await current.close()
        return code, state

    assert asyncio.run(scenario()) == (4401, "connected")
