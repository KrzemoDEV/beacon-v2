"""FastAPI dependencies shared by the routes.

A dependency is a function FastAPI calls before the route, passing its
result in as an argument. ``Annotated[AsyncSession, Depends(get_db)]`` reads
"an AsyncSession, obtained by calling get_db", and the aliases below (``Db``,
``CurrentUser``) let each route say that in one word.
"""

import time
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth import cookies, logins
from beacon.auth.principals import OWNER, Principal, authenticate_agent, bearer_token
from beacon.config import Settings
from beacon.github.client import GitHubClient
from beacon.hub import Hub


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_hub(request: Request) -> Hub:
    hub: Hub = request.app.state.hub
    return hub


def get_github(request: Request) -> GitHubClient:
    """The GitHub App's client (tests override this dependency with one
    that talks to the fake GitHub)."""
    github: GitHubClient = request.app.state.github
    return github


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    # A generator dependency: FastAPI runs it up to `yield`, hands the
    # session to the route, and finishes the `async with` (closing the
    # session) after the response is built.
    async with request.app.state.session_factory() as session:
        yield session


def login_key(settings: Settings) -> bytes | None:
    """The cookie signing key, or None when login is not configured."""
    if settings.panel_password_hash is None or settings.secret_key is None:
        return None
    return cookies.signing_key(
        settings.secret_key.get_secret_value(), settings.panel_password_hash.get_secret_value()
    )


async def current_login(request: Request) -> cookies.Login | None:
    """The login the request's cookie stands for: signed, not expired and not
    logged out. None for anything else, login not configured included."""
    key = login_key(get_settings(request))
    value = request.cookies.get(cookies.COOKIE_NAME)
    if key is None or value is None:
        return None
    login = cookies.verify(key, value, int(time.time()))
    if login is None:
        return None
    # A session of its own, closed again before the route runs. The request's
    # `Db` stays open until the response is sent, and for a live stream that
    # would hold a pooled connection, idle in a transaction, for hours.
    async with request.app.state.session_factory() as db:
        if await logins.is_revoked(db, login):
            return None
    return login


async def require_login(request: Request) -> cookies.Login:
    """The panel user's login, from a valid cookie.

    503, not 401, when login is not configured at all: the fix is on the
    server, and the panel shows a different message for it.
    """
    if login_key(get_settings(request)) is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "panel login is not configured (BEACON_PANEL_PASSWORD_HASH, BEACON_SECRET_KEY)",
        )
    login = await current_login(request)
    if login is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not logged in")
    return login


# For routes that need the login itself (its id): `login: CurrentLogin`.
CurrentLogin = Annotated[cookies.Login, Depends(require_login)]


async def require_human(_login: CurrentLogin) -> Principal:
    """``require_login`` for routes that record who did something. FastAPI
    runs a dependency once per request, so a route with both checks the
    cookie once."""
    return OWNER


Db = Annotated[AsyncSession, Depends(get_db)]


async def require_agent(db: Db, authorization: Annotated[str | None, Header()] = None) -> Principal:
    """The enrolled machine whose agent credential the request carries."""
    token = bearer_token(authorization)
    machine = await authenticate_agent(db, token) if token else None
    if machine is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or revoked agent credential")
    return machine


SettingsDep = Annotated[Settings, Depends(get_settings)]
HubDep = Annotated[Hub, Depends(get_hub)]
GitHubDep = Annotated[GitHubClient, Depends(get_github)]
# For routes that need the check but no value: `dependencies=[CurrentUser]`.
CurrentUser = Depends(require_login)
# For routes that record who did something: `actor: HumanPrincipal`.
HumanPrincipal = Annotated[Principal, Depends(require_human)]
# For routes a machine's agent calls with its own credential: `machine: AgentPrincipal`.
AgentPrincipal = Annotated[Principal, Depends(require_agent)]
