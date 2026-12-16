import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth import cookies, logins
from beacon.auth.passwords import hash_password, verify_password
from beacon.auth.throttle import LOCKOUT_SECONDS, MAX_FAILURES, LoginThrottle
from beacon.config import Settings
from beacon.hub import CLOSED, Hub
from beacon.main import create_app
from tests.board_helpers import run_db
from tests.conftest import PASSWORD


def test_password_hash_round_trip() -> None:
    encoded = hash_password("s3cret-enough")
    assert encoded.startswith("scrypt:32768:8:1:")
    assert verify_password("s3cret-enough", encoded)
    assert not verify_password("wrong", encoded)


def test_malformed_hash_is_a_mismatch_not_a_crash() -> None:
    for broken in ["", "scrypt:1:2", "bcrypt:x:y:z:a:b", "scrypt:a:b:c:!!!:!!!"]:
        assert not verify_password("anything", broken)


def test_cookie_signature_and_expiry() -> None:
    key = cookies.signing_key("secret", "hash")
    now = int(time.time())
    value = cookies.issue(key, now + 60)
    login = cookies.verify(key, value, now)
    assert login == cookies.Login(id=value.split(".")[1], expires_at=now + 60)
    assert cookies.verify(key, value, now + 61) is None
    assert cookies.verify(cookies.signing_key("secret", "other-hash"), value, now) is None
    tampered_expiry = f"{now + 9999}{value[value.index('.') :]}"
    assert cookies.verify(key, tampered_expiry, now) is None
    assert cookies.verify(key, "garbage", now) is None


def test_throttle_locks_after_repeated_failures() -> None:
    throttle = LoginThrottle()
    for _ in range(MAX_FAILURES):
        assert throttle.locked_for("ip", 100.0) == 0
        throttle.failed("ip", 100.0)
    assert throttle.locked_for("ip", 100.0) == LOCKOUT_SECONDS
    assert throttle.locked_for("other-ip", 100.0) == 0
    assert throttle.locked_for("ip", 100.0 + LOCKOUT_SECONDS) == 0


def test_login_sets_an_httponly_cookie(client: TestClient) -> None:
    assert client.get("/api/auth/me").json() == {"configured": True, "authenticated": False}

    response = client.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    # The test client talks plain http: a Secure cookie would never come back.
    assert "Secure" not in set_cookie

    assert client.get("/api/auth/me").json()["authenticated"] is True
    assert client.get("/api/sessions").status_code == 200


def test_cookie_is_secure_over_https(settings: Settings) -> None:
    with TestClient(create_app(settings), base_url="https://beacon.test") as client:
        response = client.post("/api/auth/login", json={"password": PASSWORD})
    assert "Secure" in response.headers["set-cookie"]


def test_cookie_secure_setting_marks_it_secure_whatever_the_scheme(settings: Settings) -> None:
    # Behind a TLS proxy whose address uvicorn does not trust, the request looks like plain http.
    behind_tls = settings.model_copy(update={"cookie_secure": True})
    with TestClient(create_app(behind_tls)) as client:
        response = client.post("/api/auth/login", json={"password": PASSWORD})
    assert "Secure" in response.headers["set-cookie"]


def test_wrong_password_is_401_and_repeated_failures_429(client: TestClient) -> None:
    for _ in range(MAX_FAILURES):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    locked = client.post("/api/auth/login", json={"password": PASSWORD})
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0


def test_a_parallel_burst_cannot_outrun_the_lockout(client: TestClient) -> None:
    # Every request is counted before its (slow) password check starts, so only
    # MAX_FAILURES of a burst get as far as being verified.
    with ThreadPoolExecutor(max_workers=3 * MAX_FAILURES) as pool:
        futures = [
            pool.submit(client.post, "/api/auth/login", json={"password": "nope"})
            for _ in range(3 * MAX_FAILURES)
        ]
        codes = sorted(f.result().status_code for f in futures)
    assert codes.count(401) == MAX_FAILURES
    assert codes.count(429) == 2 * MAX_FAILURES
    # Locked out: even the right password is refused.
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429


def test_a_successful_login_resets_earlier_failures(client: TestClient) -> None:
    for _ in range(MAX_FAILURES - 1):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
    # The success left no phantom failure: a full allowance is available again.
    for _ in range(MAX_FAILURES):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401


def test_logout_clears_the_cookie(user_client: TestClient) -> None:
    assert user_client.post("/api/auth/logout").status_code == 204
    assert user_client.get("/api/sessions").status_code == 401


def test_logout_revokes_the_login_on_the_server(user_client: TestClient) -> None:
    old = user_client.cookies[cookies.COOKIE_NAME]

    assert user_client.post("/api/auth/logout").status_code == 204

    # A copy of the cookie kept elsewhere (another tab's jar, a stolen one) no longer works.
    user_client.cookies.set(cookies.COOKIE_NAME, old)
    assert user_client.get("/api/sessions").status_code == 401
    assert user_client.get("/api/auth/me").json()["authenticated"] is False
    assert user_client.get("/api/projects/nosuch/ledger/entries").status_code == 401


def test_logout_leaves_the_other_logins_alone(user_client: TestClient) -> None:
    first = user_client.cookies[cookies.COOKIE_NAME]
    assert user_client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204

    assert user_client.post("/api/auth/logout").status_code == 204

    user_client.cookies.set(cookies.COOKIE_NAME, first)
    assert user_client.get("/api/sessions").status_code == 200


def test_logout_ends_the_open_streams_of_that_login(user_client: TestClient) -> None:
    value = user_client.cookies[cookies.COOKIE_NAME]
    login = value.split(".")[1]
    hub: Hub = user_client.app.state.hub  # type: ignore[attr-defined]
    with hub.subscribe(login=login) as mine, hub.subscribe(login="another") as other:
        assert user_client.post("/api/auth/logout").status_code == 204

        assert mine.get_nowait() is CLOSED
        assert mine.empty()
        assert other.empty()
        assert len(hub) == 1


def test_logout_is_audited(user_client: TestClient) -> None:
    user_client.post("/api/auth/logout")
    user_client.post("/api/auth/login", json={"password": PASSWORD})
    actions = [row["action"] for row in user_client.get("/api/audit").json()]
    assert "auth.logout" in actions


def test_logout_without_a_login_is_harmless(client: TestClient) -> None:
    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.set(cookies.COOKIE_NAME, "1.2.3")
    assert client.post("/api/auth/logout").status_code == 204


def test_revoked_logins_are_forgotten_once_their_cookie_has_expired(settings: Settings) -> None:
    start = datetime.now(UTC)
    stamp = int(start.timestamp())

    async def go(db: AsyncSession) -> list[str]:
        await logins.revoke(db, cookies.Login(id="old", expires_at=stamp + 60), start)
        later = start + timedelta(seconds=120)
        await logins.revoke(db, cookies.Login(id="new", expires_at=stamp + 600), later)
        await db.commit()
        return list(await db.scalars(text("SELECT login_id FROM revoked_logins")))

    assert run_db(settings, go) == ["new"]


def test_changing_the_password_logs_everyone_out(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        cookie = client.cookies[cookies.COOKIE_NAME]

    new_hash = SecretStr(hash_password("a-new-password"))
    changed = settings.model_copy(update={"panel_password_hash": new_hash})
    with TestClient(create_app(changed)) as client:
        client.cookies.set(cookies.COOKIE_NAME, cookie)
        assert client.get("/api/sessions").status_code == 401


def test_unconfigured_login_is_503(settings: Settings) -> None:
    unconfigured = settings.model_copy(update={"secret_key": None})
    with TestClient(create_app(unconfigured)) as client:
        assert client.get("/api/auth/me").json() == {"configured": False, "authenticated": False}
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 503


# What an unset variable looks like in practice: compose.yaml passes it as an
# empty string. A key derived from empty values is one anybody can compute.
@pytest.mark.parametrize("blank", ["", "   "])
@pytest.mark.parametrize(
    "missing",
    [
        ("BEACON_PANEL_PASSWORD_HASH", "BEACON_SECRET_KEY"),
        ("BEACON_PANEL_PASSWORD_HASH",),
        ("BEACON_SECRET_KEY",),
    ],
)
def test_blank_login_settings_keep_the_panel_closed(
    database_url: str,
    password_hash: str,
    monkeypatch: pytest.MonkeyPatch,
    missing: tuple[str, ...],
    blank: str,
) -> None:
    values = {"BEACON_PANEL_PASSWORD_HASH": password_hash, "BEACON_SECRET_KEY": "a-real-key"}
    values.update(dict.fromkeys(missing, blank))
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    settings = Settings(database_url=database_url)

    # The cookie an attacker would make from the blank values.
    key = cookies.signing_key(values["BEACON_SECRET_KEY"], values["BEACON_PANEL_PASSWORD_HASH"])
    with TestClient(create_app(settings)) as client:
        client.cookies.set(cookies.COOKIE_NAME, cookies.issue(key, int(time.time()) + 60))
        assert client.get("/api/sessions").status_code == 503
        assert client.get("/api/auth/me").json() == {"configured": False, "authenticated": False}
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 503


@pytest.mark.parametrize("name", ["ingest_secret", "panel_password_hash", "secret_key"])
def test_a_blank_secret_is_unset_however_it_is_passed(name: str) -> None:
    assert getattr(Settings.model_validate({name: "  "}), name) is None
    assert getattr(Settings.model_validate({name: SecretStr("")}), name) is None


def test_an_empty_variable_means_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEACON_PUBLIC_URL", "")
    monkeypatch.setenv("BEACON_STALE_AFTER_SECONDS", "")
    settings = Settings()
    assert settings.public_url is None
    assert settings.stale_after_seconds == 900


@pytest.mark.parametrize("days", [0, -1])
def test_hook_output_retention_must_be_at_least_a_day(days: int) -> None:
    # 0 would make the daily prune delete every stored answer.
    with pytest.raises(ValidationError):
        Settings(hook_outputs_retention_days=days)


# Credentials are attacker-controlled text. Starlette decodes header bytes as
# latin-1, so a non-ASCII byte reaches the verifiers as a str with a char
# above 0x7F, which hmac.compare_digest refuses with a TypeError.
HOSTILE_VALUES = ["\xe9", "\u0142", "\x00", "a" * 8192, "\x7f\x80\xff"]


@pytest.mark.parametrize("hostile", HOSTILE_VALUES)
def test_cookie_with_hostile_signature_is_invalid_not_an_error(hostile: str) -> None:
    key = cookies.signing_key("secret", "hash")
    now = int(time.time())
    assert cookies.verify(key, f"{now + 60}.nonce.{hostile}", now) is None


@pytest.mark.parametrize("hostile", ["\xe9", "a" * 8192, "\x00"])
def test_hostile_login_cookie_is_401_not_500(client: TestClient, hostile: str) -> None:
    raw = b"beacon_login=1.2." + hostile.encode("latin-1")
    response = client.get("/api/sessions", headers={"Cookie": raw})
    assert response.status_code == 401
    assert client.get("/api/auth/me", headers={"Cookie": raw}).json()["authenticated"] is False


@pytest.mark.parametrize("hostile", ["\xe9", "\x7f\xff"])
def test_hostile_ingest_token_is_401_not_500(client: TestClient, hostile: str) -> None:
    from tests.conftest import make_event

    raw = b"Bearer v1.cGF5bG9hZA." + hostile.encode("latin-1")
    response = client.post("/events", json=make_event(), headers={"Authorization": raw})
    assert response.status_code == 401


def test_overlong_password_is_refused_before_scrypt(client: TestClient) -> None:
    # Each guess costs a 32 MiB scrypt run, so the input is bounded.
    response = client.post("/api/auth/login", json={"password": "x" * 100_000})
    assert response.status_code == 422
