import asyncio
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import machines
from beacon.config import SHELL_SAFE_URL, Settings
from beacon.domain.status import SessionStatus
from beacon.main import create_app
from beacon.models import AgentSession, Enrollment, Machine
from beacon.realtime.bus import notify
from tests.board_helpers import add_project, fetch, now, run_db
from tests.conftest import auth_for, enroll_machine, live_stream, make_event
from tests.test_bus import bench

# Kept as a short local name; the helper lives in conftest for other test files.
_enroll = enroll_machine


def _post(client: TestClient, token: str, **overrides: object) -> int:
    event = make_event(**overrides)
    response = client.post("/events", json=event, headers={"Authorization": f"Bearer {token}"})
    return response.status_code


def test_panel_routes_require_login(client: TestClient) -> None:
    assert client.post("/api/enrollments").status_code == 401
    assert client.get("/api/machines").status_code == 401
    assert client.post("/api/machines/x/revoke").status_code == 401


def test_enrollment_gives_a_command_with_the_token_outside_the_url(user_client: TestClient) -> None:
    body = user_client.post("/api/enrollments").json()
    assert body["token"].startswith("be_")
    assert body["command"] == (
        f"curl -fsSL http://testserver/install.sh | sh -s -- {body['token']}"
    )


def test_public_url_overrides_the_request_address(settings: Settings) -> None:
    configured = settings.model_copy(update={"public_url": "https://beacon.example/"})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": "correct horse battery staple"})
        command = client.post("/api/enrollments").json()["command"]
    assert command.startswith("curl -fsSL https://beacon.example/install.sh |")


def test_the_command_can_use_another_address_than_the_public_url(settings: Settings) -> None:
    # The machine cannot resolve (or trust) the public name: the panel user picks an IP.
    configured = settings.model_copy(update={"public_url": "https://beacon.example"})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": "correct horse battery staple"})
        body = client.post("/api/enrollments", json={"base_url": " http://10.0.0.5:8000/ "}).json()
    assert body["command"] == (
        "curl -fsSL http://10.0.0.5:8000/install.sh | "
        f"BEACON_INSTALL_URL='http://10.0.0.5:8000' sh -s -- {body['token']}"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://x.example/'; rm -rf ~; '",
        "ftp://x.example",
        "x.example",
        "http://a b",
        "http://$(id)",
    ],
)
def test_an_unsafe_base_url_is_refused(user_client: TestClient, url: str) -> None:
    assert user_client.post("/api/enrollments", json={"base_url": url}).status_code == 400


def test_a_custom_address_works_even_when_the_default_cannot_be_built(settings: Settings) -> None:
    hostile = settings.model_copy(update={"public_url": "https://x.example/'; rm -rf ~; '"})
    with TestClient(create_app(hostile)) as client:
        client.post("/api/auth/login", json={"password": "correct horse battery staple"})
        assert client.post("/api/enrollments").status_code == 500
        assert (
            client.post("/api/enrollments", json={"base_url": "http://10.0.0.5"}).status_code == 201
        )


def test_the_install_script_obeys_the_address_the_command_gives(
    client: TestClient, tmp_path: Path
) -> None:
    # Run the real script with curl and python3 replaced by recorders.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name in ("curl", "python3"):
        stub = bin_dir / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
        stub.chmod(0o755)
    script = client.get("/install.sh").text

    def run(extra_env: dict[str, str]) -> str:
        log.write_text("")
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", **extra_env}
        subprocess.run(["sh", "-s", "--", "be_tok"], input=script, text=True, env=env, check=True)
        return log.read_text()

    assert "http://testserver/reporter/" in run({})
    moved = run({"BEACON_INSTALL_URL": "http://10.0.0.5:8000"})
    assert "testserver" not in moved
    assert "http://10.0.0.5:8000/reporter/beacon_reporter.py" in moved
    assert "--beacon-url http://10.0.0.5:8000 --enroll-token be_tok" in moved


def test_an_unsafe_url_is_never_put_into_a_shell_command(settings: Settings) -> None:
    hostile = settings.model_copy(update={"public_url": "https://x.example/'; rm -rf ~; '"})
    with TestClient(create_app(hostile)) as client:
        client.post("/api/auth/login", json={"password": "correct horse battery staple"})
        assert client.post("/api/enrollments").status_code == 500
        assert client.get("/install.sh").status_code == 500


def test_an_unsafe_request_address_is_never_put_into_the_install_script(
    settings: Settings,
) -> None:
    # With BEACON_PUBLIC_URL unset the address comes from the request. Starlette
    # drops a hostile Host before it gets here, so the check is exercised with a
    # request whose base_url is already hostile (the defence in depth).
    from fastapi import HTTPException

    from beacon.api.machines import base_url

    class Hostile:
        base_url = "http://x.example/'; rm -rf ~; '"

    with pytest.raises(HTTPException) as refused:
        base_url(Hostile(), settings)  # type: ignore[arg-type]
    assert refused.value.status_code == 500


def test_an_enrolled_machine_reports_with_its_token(user_client: TestClient) -> None:
    token = _enroll(user_client)
    assert token.startswith("bm_")
    assert _post(user_client, token) == 204

    who = user_client.get("/machine", headers={"Authorization": f"Bearer {token}"}).json()
    assert who["machine"] == "mac-mini"
    machine = user_client.get("/api/machines").json()[0]
    assert machine["name"] == "mac-mini"
    assert machine["last_seen_at"] is not None


def test_an_enrollment_token_works_once(user_client: TestClient) -> None:
    token = user_client.post("/api/enrollments").json()["token"]
    body = {"token": token, "machine": "one"}
    assert user_client.post("/api/enroll", json=body).status_code == 200
    assert user_client.post("/api/enroll", json=body | {"machine": "two"}).status_code == 401


def test_an_expired_enrollment_token_is_refused(user_client: TestClient) -> None:
    token = user_client.post("/api/enrollments").json()["token"]

    async def expire(session_factory: object) -> None:
        async with session_factory() as db:  # type: ignore[operator]
            await db.execute(
                update(Enrollment).values(expires_at=Enrollment.created_at - timedelta(seconds=1))
            )
            await db.commit()

    user_client.portal.call(expire, user_client.app.state.session_factory)  # type: ignore[attr-defined]
    assert user_client.post("/enroll", json={"token": token, "machine": "m"}).status_code == 401


@pytest.mark.parametrize("name", ["", "has space", "pipe|name", "-leading-dash", "x" * 101])
def test_machine_names_are_restricted(user_client: TestClient, name: str) -> None:
    token = user_client.post("/api/enrollments").json()["token"]
    assert user_client.post("/enroll", json={"token": token, "machine": name}).status_code == 422


def test_a_token_only_reports_under_its_own_name(user_client: TestClient) -> None:
    token = _enroll(user_client, "studio")
    assert _post(user_client, token, machine="studio") == 204
    assert _post(user_client, token, machine="studio.local", session_id="other") == 403


def test_a_revoked_machine_cannot_report(user_client: TestClient) -> None:
    token = _enroll(user_client)
    machine_id = user_client.get("/api/machines").json()[0]["machine_id"]

    revoked = user_client.post(f"/api/machines/{machine_id}/revoke").json()
    assert revoked["revoked_at"] is not None
    assert _post(user_client, token) == 401
    # Idempotent: revoking again keeps the first time.
    again = user_client.post(f"/api/machines/{machine_id}/revoke").json()
    assert again["revoked_at"] == revoked["revoked_at"]


def test_re_enrolling_a_name_replaces_the_old_credential(user_client: TestClient) -> None:
    old = _enroll(user_client)
    new = _enroll(user_client)
    assert _post(user_client, old) == 401
    assert _post(user_client, new) == 204
    machines = user_client.get("/api/machines").json()
    assert [m["revoked_at"] is None for m in machines] == [True, False]  # live first


def test_a_machine_cannot_write_another_machines_session(user_client: TestClient) -> None:
    alice = _enroll(user_client, "alice")
    mallory = _enroll(user_client, "mallory")
    assert _post(user_client, alice, machine="alice", session_id="s") == 204
    assert _post(user_client, mallory, machine="mallory", session_id="s") == 403


def test_unknown_machine_token_is_401(client: TestClient) -> None:
    assert _post(client, "bm_not-a-real-token") == 401
    assert client.get("/machine", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_install_script_and_reporter_files(client: TestClient) -> None:
    script = client.get("/install.sh")
    assert script.status_code == 200
    assert "BEACON_URL='http://testserver'" in script.text

    reporter = client.get("/reporter/beacon_reporter.py")
    assert reporter.status_code == 200
    assert "def cmd_report" in reporter.text
    assert client.get("/reporter/beacon-hook.sh").status_code == 200
    assert "/reporter/beacon_wake.py" in script.text
    assert client.get("/reporter/beacon_wake.py").status_code == 200


@pytest.mark.parametrize("name", ["ruff.toml", "..%2Fbackend%2Fpyproject.toml", "nope.py"])
def test_only_the_reporter_files_are_served(client: TestClient, name: str) -> None:
    assert client.get(f"/reporter/{name}").status_code == 404


@pytest.mark.parametrize(
    "url", ["http://[::1]:8000", "https://[2001:db8::1]", "http://[::ffff:10.0.0.1]:80/panel"]
)
def test_a_bracketed_ipv6_host_is_a_safe_url(settings: Settings, url: str) -> None:
    configured = settings.model_copy(update={"public_url": url})
    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": "correct horse battery staple"})
        command = client.post("/api/enrollments").json()["command"]
    assert command.startswith(f"curl -fsSL {url}/install.sh |")


@pytest.mark.parametrize(
    "url",
    [
        "http://host.example\n",
        "http://host.example/x\nrm -rf ~",
        "http://host.example/ x",
        "http://host.example/'x'",
        'http://host.example/"x"',
        "http://host.example/$HOME",
        "http://host.example/`id`",
        "http://host.example/;id",
        "http://[::1;id]:8000",
        "http://[::1]x",
    ],
)
def test_url_with_shell_metacharacters_is_refused(url: str) -> None:
    assert SHELL_SAFE_URL.fullmatch(url) is None


def test_a_lost_enrollment_race_is_a_409_and_keeps_the_token(
    user_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = user_client.post("/api/enrollments").json()["token"]
    real = machines.redeem_enrollment

    async def lose_the_race(*args: Any, **kwargs: Any) -> Any:
        await real(*args, **kwargs)
        # What Postgres raises when a concurrent redemption took the name.
        raise IntegrityError("INSERT INTO machines", {}, Exception("uq_machines_live_name"))

    monkeypatch.setattr(machines, "redeem_enrollment", lose_the_race)
    body = {"token": token, "machine": "mac-mini"}
    assert user_client.post("/enroll", json=body).status_code == 409

    # Rolled back: the token was not consumed, and no machine was created.
    monkeypatch.setattr(machines, "redeem_enrollment", real)
    assert user_client.get("/api/machines").json() == []
    assert user_client.post("/enroll", json=body).status_code == 200


# --- tools and session counts per machine -------------------------------------------------


def _add_session(
    settings: Settings,
    session_id: str,
    *,
    machine: str = "mac-mini",
    tool: str = "claude-code",
    status: SessionStatus = SessionStatus.WORKING,
    seen_ago: timedelta = timedelta(0),
    project_id: str | None = None,
) -> None:
    async def go(db: AsyncSession) -> None:
        at = now() - seen_ago
        db.add(
            AgentSession(
                session_id=session_id,
                machine=machine,
                tool=tool,
                status=status,
                first_seen_at=at,
                last_event_at=at,
                last_event_received_at=at,
                news_at=at,
                project_id=project_id,
            )
        )

    run_db(settings, go)


def _machine(client: TestClient, name: str = "mac-mini") -> dict[str, Any]:
    (found,) = [m for m in client.get("/api/machines").json() if m["name"] == name]
    return found


def test_a_machine_without_sessions_has_no_tools_and_zero_counts(user_client: TestClient) -> None:
    _enroll(user_client)
    machine = _machine(user_client)
    assert machine["tools"] == []
    assert machine["sessions"] == {
        "by_status": {"idle": 0, "working": 0, "ready": 0, "waiting": 0, "error": 0, "done": 0},
        "live": 0,
        "stale": 0,
    }


def test_a_machine_lists_its_tools_and_counts_its_sessions(
    user_client: TestClient, settings: Settings
) -> None:
    _enroll(user_client)
    add_project(settings, "p-long", "long", stale_after_seconds=7200)
    hour = timedelta(hours=1)
    _add_session(settings, "fresh", tool="claude-code")
    # Quiet for an hour: stale under the 15-minute default.
    _add_session(settings, "quiet", tool="omp", status=SessionStatus.WAITING, seen_ago=hour)
    # Finished sessions are not live and never stale, however old.
    _add_session(settings, "ended", tool="claude-code", status=SessionStatus.DONE, seen_ago=hour)
    # The same hour is fine under this project's own two-hour threshold.
    _add_session(
        settings,
        "patient",
        tool="omp",
        status=SessionStatus.WORKING,
        seen_ago=hour,
        project_id="p-long",
    )
    # Another machine's session counts for that machine only.
    _add_session(settings, "elsewhere", machine="other", tool="codex")

    machine = _machine(user_client)
    assert machine["tools"] == ["claude-code", "omp"]
    assert machine["sessions"] == {
        "by_status": {"idle": 0, "working": 2, "ready": 0, "waiting": 1, "error": 0, "done": 1},
        "live": 3,
        "stale": 1,
    }


def test_a_revoked_machine_keeps_its_tools_and_counts(
    user_client: TestClient, settings: Settings
) -> None:
    _enroll(user_client)
    _add_session(settings, "s1", tool="omp", status=SessionStatus.ERROR)
    machine_id = _machine(user_client)["machine_id"]

    revoked = user_client.post(f"/api/machines/{machine_id}/revoke").json()
    listed = _machine(user_client)
    for body in (revoked, listed):
        assert body["tools"] == ["omp"]
        assert body["sessions"]["by_status"]["error"] == 1
        assert body["sessions"]["live"] == 1


def _count_statements(client: TestClient, path: str) -> int:
    engine = client.app.state.engine.sync_engine  # type: ignore[attr-defined]
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(path).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(seen)


def test_the_machine_list_costs_the_same_for_one_machine_or_five(
    user_client: TestClient, settings: Settings
) -> None:
    _enroll(user_client, "m0")
    _add_session(settings, "s-m0", machine="m0")
    one = _count_statements(user_client, "/api/machines")

    for i in range(1, 5):
        _enroll(user_client, f"m{i}")
        _add_session(settings, f"s-m{i}", machine=f"m{i}", tool="omp")
    five = _count_statements(user_client, "/api/machines")

    assert len(user_client.get("/api/machines").json()) == 5
    assert five == one


# --- following an enrollment ---------------------------------------------------------------


def test_an_enrollment_tells_its_id_and_the_address_in_its_command(
    user_client: TestClient,
) -> None:
    body = user_client.post("/api/enrollments").json()
    assert body["enrollment_id"]
    assert body["base_url"] == "http://testserver"
    assert body["base_url"] in body["command"]

    custom = user_client.post("/api/enrollments", json={"base_url": " http://10.0.0.5:8000/ "})
    assert custom.json()["base_url"] == "http://10.0.0.5:8000"


def test_an_enrollment_status_before_use(user_client: TestClient) -> None:
    created = user_client.post("/api/enrollments").json()
    status = user_client.get(f"/api/enrollments/{created['enrollment_id']}")
    assert status.status_code == 200
    assert status.json() == {
        "expires_at": created["expires_at"],
        "used_at": None,
        "machine": None,
    }


def test_an_enrollment_status_follows_the_machine_to_its_first_report(
    user_client: TestClient,
) -> None:
    created = user_client.post("/api/enrollments").json()
    url = f"/api/enrollments/{created['enrollment_id']}"
    redeemed = user_client.post(
        "/enroll", json={"token": created["token"], "machine": "laptop"}
    ).json()

    # Redeemed, but the machine has not reported yet.
    after_redeem = user_client.get(url).json()
    assert after_redeem["used_at"] is not None
    assert after_redeem["machine"]["machine_id"] == redeemed["machine_id"]
    assert after_redeem["machine"]["name"] == "laptop"
    assert after_redeem["machine"]["last_seen_at"] is None

    assert _post(user_client, redeemed["token"], machine="laptop") == 204
    after_report = user_client.get(url).json()
    assert after_report["machine"]["last_seen_at"] is not None
    assert after_report["used_at"] == after_redeem["used_at"]


def test_an_expired_enrollment_status_has_no_machine(user_client: TestClient) -> None:
    created = user_client.post("/api/enrollments").json()

    async def expire(session_factory: object) -> None:
        async with session_factory() as db:  # type: ignore[operator]
            await db.execute(
                update(Enrollment).values(expires_at=Enrollment.created_at - timedelta(seconds=1))
            )
            await db.commit()

    user_client.portal.call(expire, user_client.app.state.session_factory)  # type: ignore[attr-defined]
    body = user_client.get(f"/api/enrollments/{created['enrollment_id']}").json()
    assert body["used_at"] is None
    assert body["machine"] is None
    assert body["expires_at"] < created["expires_at"]


def test_an_unknown_enrollment_is_a_404_and_needs_a_login(client: TestClient) -> None:
    assert client.get("/api/enrollments/nope").status_code == 401
    client.post("/api/auth/login", json={"password": "correct horse battery staple"})
    assert client.get("/api/enrollments/nope").status_code == 404


def test_no_response_about_an_enrollment_carries_a_token_or_its_hash(
    user_client: TestClient,
) -> None:
    created = user_client.post("/api/enrollments").json()
    redeemed = user_client.post(
        "/enroll", json={"token": created["token"], "machine": "laptop"}
    ).json()
    secrets = [
        created["token"],
        machines.hash_token(created["token"]),
        redeemed["token"],
        machines.hash_token(redeemed["token"]),
    ]

    for path in (f"/api/enrollments/{created['enrollment_id']}", "/api/machines"):
        text = user_client.get(path).text
        assert not [secret for secret in secrets if secret in text], path
    status = user_client.get(f"/api/enrollments/{created['enrollment_id']}").json()
    assert set(status) == {"expires_at", "used_at", "machine"}


# --- live frames ---------------------------------------------------------------------------


def test_a_machine_frame_for_each_change(user_client: TestClient) -> None:
    created = user_client.post("/api/enrollments").json()
    with live_stream(user_client) as next_message:
        redeemed = user_client.post(
            "/enroll", json={"token": created["token"], "machine": "laptop"}
        ).json()
        machine_id = redeemed["machine_id"]
        assert next_message() == {"type": "machine", "machine_id": machine_id, "change": "enrolled"}

        # The first report: a machine frame, then the session's own.
        assert _post(user_client, redeemed["token"], machine="laptop") == 204
        assert next_message() == {
            "type": "machine",
            "machine_id": machine_id,
            "change": "first_report",
        }
        assert next_message()["type"] == "session"

        # Later reports announce only the session.
        assert _post(user_client, redeemed["token"], machine="laptop") == 204
        assert next_message()["type"] == "session"

        user_client.post(f"/api/machines/{machine_id}/revoke")
        assert next_message() == {"type": "machine", "machine_id": machine_id, "change": "revoked"}

        # Revoking again changes nothing, so it says nothing: the next frame is
        # this enrollment's, not a second "revoked".
        user_client.post(f"/api/machines/{machine_id}/revoke")
        again = user_client.post("/api/enrollments").json()
        user_client.post("/enroll", json={"token": again["token"], "machine": "desk"})
        assert next_message()["change"] == "enrolled"


def test_re_enrolling_a_name_announces_the_retired_machine(user_client: TestClient) -> None:
    with live_stream(user_client) as next_message:
        _enroll(user_client)
        first = next_message()
        _enroll(user_client)
        frames = [next_message(), next_message()]
    assert first["change"] == "enrolled"
    assert {f["machine_id"] for f in frames if f["change"] == "revoked"} == {first["machine_id"]}
    assert [f["change"] for f in frames].count("enrolled") == 1


def test_two_first_reports_at_once_announce_one_first_report(settings: Settings) -> None:
    async def scenario() -> None:
        async with bench(settings) as b:
            async with b.publisher() as db:
                db.add(Machine(machine_id="m1", name="laptop", token_hash="x", enrolled_at=now()))
                await db.commit()
            first, second = b.publisher(), b.publisher()
            async with first, second:
                await machines.touch(first, "m1", now())  # holds the row until it commits
                racing = asyncio.create_task(machines.touch(second, "m1", now()))
                await asyncio.sleep(0.3)  # the second one is waiting for the first's lock
                assert not racing.done()
                await first.commit()
                await racing
                await second.commit()

            assert await b.next() == {
                "type": "machine",
                "machine_id": "m1",
                "change": "first_report",
            }
            # A marker proves nothing else was sent before it.
            async with b.publisher() as db:
                await notify(db, "ping", {})
                await db.commit()
            assert (await b.next())["type"] == "ping"

    asyncio.run(scenario())


# --- the OS a machine runs ---------------------------------------------------------------


def _enroll_with(client: TestClient, **fields: object) -> str:
    token = client.post("/api/enrollments").json()["token"]
    body = {"token": token, "machine": "mac-mini", **fields}
    response = client.post("/enroll", json=body)
    assert response.status_code == 200, response.text
    machine_token: str = response.json()["token"]
    return machine_token


def _platform(client: TestClient) -> tuple[str | None, str | None]:
    machine = _machine(client)
    return machine["os"], machine["arch"]


def test_a_machine_says_its_os_when_it_enrolls(user_client: TestClient) -> None:
    _enroll_with(user_client, os="macOS 15.1", arch="arm64")

    assert _platform(user_client) == ("macOS 15.1", "arm64")


def test_a_reporter_from_before_the_os_enrolls_without_one(user_client: TestClient) -> None:
    _enroll(user_client)

    assert _platform(user_client) == (None, None)


@pytest.mark.parametrize(
    ("hostname", "expected"),
    [
        ("mac-mini\ncurl example.com | sh", "mac-mini curl example.com | sh"),
        ("mac-mini\r\x1b[2J\u202e", "mac-mini [2J"),
        ("\n\t", None),
        ("Studio de Łukasz", "Studio de Łukasz"),
    ],
    ids=["newline", "cr-escape-bidi", "nothing-visible", "non-ascii"],
)
def test_the_hostname_is_one_line(
    user_client: TestClient, hostname: str, expected: str | None
) -> None:
    _enroll_with(user_client, hostname=hostname)

    assert _machine(user_client)["hostname"] == expected


def test_the_os_is_one_bounded_line(user_client: TestClient) -> None:
    _enroll_with(
        user_client,
        os="Ubuntu\x1b[31m 24.04\n\u202eLTS" + "x" * 5000,
        arch="\x00\x07 ",
    )

    os_name, arch = _platform(user_client)
    # Cut like every other text from a machine: ending in the cut marker.
    assert os_name == "Ubuntu [31m 24.04 LTS" + "x" * (machines.OS_LIMIT - 22) + "…"
    assert arch is None


def test_a_session_start_brings_the_os_up_to_date(
    user_client: TestClient, settings: Settings
) -> None:
    token = _enroll_with(user_client, os="macOS 15.1", arch="arm64")

    assert _post(user_client, token, hook_event_name="SessionStart", os="macOS 15.2") == 204
    assert _platform(user_client) == ("macOS 15.2", "arm64")  # an arch not sent is kept

    # The same again writes nothing: the row is untouched (same xmin), so a session start
    # costs no UPDATE while nothing changed.
    [before] = fetch(settings, "SELECT xmin::text AS v FROM machines")
    assert _post(user_client, token, hook_event_name="SessionStart", os="macOS 15.2") == 204
    [after] = fetch(settings, "SELECT xmin::text AS v FROM machines")
    assert after.v == before.v

    # Any other event leaves it alone.
    assert _post(user_client, token, hook_event_name="PreToolUse") == 204
    assert _platform(user_client) == ("macOS 15.2", "arm64")


def test_a_machine_on_the_shared_secret_has_no_row_to_update(
    user_client: TestClient, settings: Settings
) -> None:
    event = make_event(hook_event_name="SessionStart", os="Ubuntu 24.04", arch="x86_64")
    response = user_client.post("/events", json=event, headers=auth_for(event))

    assert response.status_code == 204
    assert fetch(settings, "SELECT machine_id FROM machines") == []
