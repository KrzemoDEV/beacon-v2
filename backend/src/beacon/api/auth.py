"""Panel login: one password, one signed cookie, revoked on logout."""

import asyncio
import time
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from beacon import audit
from beacon.api.deps import Db, HubDep, SettingsDep, current_login, login_key
from beacon.auth import cookies, logins
from beacon.auth.passwords import verify_password
from beacon.auth.principals import OWNER, Principal
from beacon.auth.throttle import LoginThrottle
from beacon.config import Settings

router = APIRouter(prefix="/auth", tags=["auth"])

# A failed login has no principal; the audit row still needs an actor.
ANONYMOUS = Principal(kind="human", id="anonymous")


class LoginRequest(BaseModel):
    # Each guess costs a 32 MiB scrypt run, so the input is bounded.
    password: str = Field(max_length=1024)


class AuthState(BaseModel):
    configured: bool
    authenticated: bool


@router.get("/me", response_model=AuthState)
async def me(request: Request, settings: SettingsDep) -> AuthState:
    """Always 200: the panel uses this to choose which screen to show."""
    return AuthState(
        configured=login_key(settings) is not None,
        authenticated=await current_login(request) is not None,
    )


def _secure(request: Request, settings: Settings) -> bool:
    """Whether the cookie is marked Secure (sent over HTTPS only).

    Over HTTPS always. Over plain http only with BEACON_COOKIE_SECURE=true: a
    Secure cookie on plain http is silently dropped by the browser and login
    never sticks (a v1 lesson), which would lock out an install on a LAN. The
    setting is for a TLS proxy whose address uvicorn does not trust: then every
    request looks like plain http here.
    """
    return settings.cookie_secure or request.url.scheme == "https"


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(
    body: LoginRequest, request: Request, response: Response, settings: SettingsDep, db: Db
) -> None:
    key = login_key(settings)
    if key is None or settings.panel_password_hash is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "panel login is not configured")

    throttle: LoginThrottle = request.app.state.login_throttle
    client = request.client.host if request.client else "unknown"
    now = time.time()
    if (wait := throttle.locked_for(client, now)) > 0:
        # `:=` (the "walrus") assigns and tests in one expression.
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many failed attempts, try again later",
            headers={"Retry-After": str(int(wait) + 1)},
        )

    # Count the attempt *before* the slow check. Everything up to the first
    # `await` runs without interruption, so check + reserve is atomic: a burst
    # of parallel requests cannot all slip past the lockout while scrypt runs.
    # A correct password clears the record again below.
    throttle.failed(client, now)

    # scrypt takes tens of milliseconds of pure CPU. Run it in a worker
    # thread so the event loop keeps serving other requests meanwhile.
    ok = await asyncio.to_thread(
        verify_password, body.password, settings.panel_password_hash.get_secret_value()
    )
    if not ok:
        # Who tried is unknown, so the actor is "anonymous" and the target is
        # the client address. Throttled attempts (429 above) are not logged:
        # a password-guessing loop would otherwise fill the table.
        audit.record(
            db,
            ANONYMOUS,
            "auth.login",
            target=client,
            outcome="denied",
            detail=audit.detail("wrong password"),
        )
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong password")
    throttle.succeeded(client)
    audit.record(db, OWNER, "auth.login", target=client)
    await db.commit()

    max_age = settings.login_max_age_days * 24 * 3600
    response.set_cookie(
        cookies.COOKIE_NAME,
        cookies.issue(key, int(now) + max_age),
        max_age=max_age,
        httponly=True,  # not readable from JavaScript
        samesite="lax",  # not sent on cross-site POSTs (CSRF)
        secure=_secure(request, settings),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, response: Response, settings: SettingsDep, db: Db, hub: HubDep
) -> None:
    """Ends this login everywhere: its cookie is refused from now on, wherever
    a copy of it is, and its open live streams end. Other logins stay."""
    login = await current_login(request)
    if login is not None:
        await logins.revoke(db, login, datetime.now(UTC))
        client = request.client.host if request.client else "unknown"
        audit.record(db, OWNER, "auth.logout", target=client)
        await db.commit()
        hub.end_login(login.id)
    response.delete_cookie(
        cookies.COOKIE_NAME, httponly=True, samesite="lax", secure=_secure(request, settings)
    )
