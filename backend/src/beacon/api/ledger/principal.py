"""Who calls the ledger: the panel user (H) or a session on its own machine (S).

The knowledge search takes the same two principals, so it uses this too.
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Query, Request, status

from beacon.api.deps import Db, current_login
from beacon.api.params import UrlText
from beacon.auth.principals import (
    OWNER,
    Principal,
    SessionNotOnMachine,
    authenticate_machine,
    bearer_token,
    session_principal,
)


async def ledger_principal(
    request: Request,
    db: Db,
    authorization: Annotated[str | None, Header()] = None,
    x_beacon_session: Annotated[str | None, Header(max_length=200)] = None,
    session_id: Annotated[UrlText | None, Query(max_length=200)] = None,
) -> Principal:
    """H from a valid login cookie, else S from a machine token and a session.

    A FastAPI dependency that *returns a value*: every route that declares
    ``principal: LedgerPrincipal`` gets the typed result, and the route
    never runs when this raises.
    """
    if await current_login(request) is not None:
        return OWNER

    token = bearer_token(authorization)
    machine = await authenticate_machine(db, token) if token else None
    if machine is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "log in, or send an enrolled machine's Bearer token with a session id",
        )
    if x_beacon_session and session_id and x_beacon_session != session_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "the X-Beacon-Session header and session_id differ"
        )
    wanted = x_beacon_session or session_id
    if not wanted:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "the ledger needs a session: send X-Beacon-Session or ?session_id=",
        )
    try:
        return await session_principal(db, machine, wanted)
    except SessionNotOnMachine as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc


LedgerPrincipal = Annotated[Principal, Depends(ledger_principal)]
