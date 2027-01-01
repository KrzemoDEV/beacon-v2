"""POST /events: hook events from reporters on the machines.

The request body is Beacon v1's (ADR-008) unchanged (``beacon.ingest.event``),
and the route is served at both ``/events`` (where v1 reporters post) and
``/api/events``, so a machine wired to v1 reports to v2 after changing nothing
but ``BEACON_URL``.

The answer is ``204 No Content``, unless the reporter opted in with the
``X-Beacon-Hook-Output`` header (a list of capabilities), the hook is one
that can carry an answer, and some contributor had something to say: then
``200`` with ``{"hook_output": {...}, "granted_tool"?: "..."}``. See
``beacon/hookout/compose.py``. v1 reporters never send that header, so they
always get 204.

What is stored, and what an event of a session in no project leaves behind,
is ``beacon.ingest.record``; this route authenticates, records, and composes
the answer. An event that is not stored is answered 204, as if it had been:
a hook must never fail.
"""

import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.deps import Db, SettingsDep
from beacon.auth.principals import Principal, authenticate_ingest
from beacon.board import task_starts
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.hookout.compose import HookContext, compose, parse_capabilities
from beacon.hookout.render import can_answer, response_body
from beacon.ingest.event import IngestEvent
from beacon.ingest.record import Dropped, Duplicate, Stored, record_event
from beacon.models import AgentSession, HookOutput
from beacon.sessions.service import announce

router = APIRouter(tags=["ingest"])


class HookAnswer(BaseModel):
    """The 200 body. ``hook_output`` is printed by the reporter as-is, after
    checking its shape; ``granted_tool`` is never printed."""

    hook_output: dict[str, Any]
    granted_tool: str | None = None


def _answer(body: str | None) -> Response:
    if body is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(content=body, media_type="application/json")


@router.post(
    "/events",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={200: {"model": HookAnswer, "description": "An answer for the hook"}},
)
async def ingest_event(
    event: IngestEvent,
    db: Db,
    settings: SettingsDep,
    authorization: Annotated[str | None, Header()] = None,
    x_beacon_hook_output: Annotated[str | None, Header()] = None,
) -> Response:
    secret = settings.ingest_secret.get_secret_value() if settings.ingest_secret else ""
    principal = await authenticate_ingest(
        db, authorization, machine=event.machine, session_id=event.session_id, ingest_secret=secret
    )
    received_at = utcnow()
    match await record_event(db, principal, event, received_at):
        case Duplicate(body=replayed):
            return _answer(replayed)
        case Dropped():
            await db.commit()
            return _answer(None)
        case Stored(event=stored):
            # A session Beacon started for a task takes it on its first
            # event, so this event's answer can carry the brief.
            await task_starts.link(db, settings, stored.session_id)
            body = await _hook_answer(
                db, settings, principal, stored, x_beacon_hook_output, received_at
            )
            # Tell open panels. The notification is part of this transaction,
            # so Postgres sends it only if the commit succeeds: a state the
            # database does not hold is never announced.
            row = await db.get_one(AgentSession, stored.session_id, populate_existing=True)
            # An answer to a Stop keeps the session going, and no prompt event follows: it
            # works on what it was just given, so it is not your turn yet. `continued_at` lets
            # the sweep take that back when the answer came too late to be used.
            if (
                body is not None
                and stored.hook_event_name == "Stop"
                and row.status is SessionStatus.READY
            ):
                row.status = SessionStatus.WORKING
                row.continued_at = received_at
            await announce(db, row, settings)
            await db.commit()
            return _answer(body)


async def _hook_answer(
    db: AsyncSession,
    settings: Settings,
    principal: Principal,
    event: IngestEvent,
    capabilities: str | None,
    received_at: datetime,
) -> str | None:
    """The answer for the hook, composed and stored in the event's own
    transaction: a contributor's writes (claiming a directive, say) commit
    together with the stored answer, or not at all. None: answer 204."""
    caps = parse_capabilities(capabilities)
    if not caps or not can_answer(event.tool, event.hook_event_name):
        return None
    body = await _compose_body(db, settings, principal, event, caps)
    db.add(HookOutput(event_id=event.event_id, body=body, created_at=received_at))
    return body


async def _compose_body(
    db: AsyncSession,
    settings: Settings,
    principal: Principal,
    event: IngestEvent,
    caps: frozenset[str],
) -> str | None:
    """The serialised answer, or None for 204."""
    assert event.hook_event_name is not None  # can_answer() checked it
    # populate_existing: re-read the row the upsert just changed, instead
    # of an older copy SQLAlchemy may hold in its identity map.
    session_row = await db.get_one(AgentSession, event.session_id, populate_existing=True)
    ctx = HookContext(
        db=db,
        settings=settings,
        principal=principal,
        session=session_row,
        event_id=event.event_id,
        tool=event.tool,
        hook=event.hook_event_name,
        caps=caps,
        tool_name=event.tool_name,
        stop_hook_active=event.stop_hook_active,
        prompt=event.message if event.hook_event_name == "UserPromptSubmit" else None,
    )
    result = await compose(ctx)
    if result is None:
        return None
    response = response_body(event.tool, result)
    # Serialised once and stored: a replay returns these exact bytes.
    return (
        json.dumps(response, ensure_ascii=False, separators=(",", ":"))
        if response is not None
        else None
    )
