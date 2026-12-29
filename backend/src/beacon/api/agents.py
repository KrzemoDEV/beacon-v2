"""The machine agent in the panel: the per-machine opt-in, its credential and its actions."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from beacon import audit, machines
from beacon.agents import credentials, dispatch
from beacon.agents.protocol import CLOSE_DISABLED, MAX_TEXT, MODEL, Tool
from beacon.agents.start import start_project_session
from beacon.agents.wake import request_close
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.machines import MachineSummary, machine_summary
from beacon.api.params import UrlText
from beacon.clock import utcnow
from beacon.errors import Conflict, NotFound
from beacon.models import AgentAction, Machine
from beacon.realtime.bus import notify

router = APIRouter(tags=["agents"], dependencies=[CurrentUser])


class AgentToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


@router.patch("/machines/{machine_id}/agent", response_model=MachineSummary)
async def set_agent_enabled(
    machine_id: UrlText, body: AgentToggle, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> MachineSummary:
    """Let (or stop letting) Beacon start and stop sessions on this machine.

    Human only, audited. Idempotent: setting the current value changes and
    records nothing."""
    row = await machines.lock_current(db, machine_id)
    if body.enabled and row.revoked_at is not None:
        raise Conflict("this machine is revoked; enroll it again first")
    if row.agent_enabled != body.enabled:
        row.agent_enabled = body.enabled
        # A refusal from before this change says nothing about the agent now.
        row.agent_refused_at = None
        verb = "enable" if body.enabled else "disable"
        audit.record(
            db,
            actor,
            f"machine.agent_{verb}",
            target=machine_id,
            payload={"name": row.name},
            detail=audit.detail(name=row.name),
        )
        await notify(db, "agent", {"machine_id": machine_id, "change": f"agent_{verb}d"})
        if not body.enabled:
            # Nothing queued for it is sent any more, and its socket, if
            # any, closes when this commits (4403).
            await dispatch.refuse_open_for_machine(db, machine_id, utcnow())
            await request_close(db, machine_id, CLOSE_DISABLED)
        await db.commit()
    return await machine_summary(db, row, settings)


class AgentCredential(BaseModel):
    # Shown once: Beacon keeps only its hash. `beacon-agent set-token` stores it.
    token: str
    issued_at: datetime


@router.post(
    "/machines/{machine_id}/agent/credential",
    response_model=AgentCredential,
    status_code=status.HTTP_201_CREATED,
)
async def issue_agent_credential(
    machine_id: UrlText, db: Db, actor: HumanPrincipal
) -> AgentCredential:
    """A new credential for this machine's agent; the old one, if any, stops
    working at once. The reporter's token is not touched."""
    now = utcnow()
    _, token = await credentials.issue(db, machine_id, actor, now)
    await db.commit()
    return AgentCredential(token=token, issued_at=now)


@router.delete("/machines/{machine_id}/agent/credential", response_model=MachineSummary)
async def revoke_agent_credential(
    machine_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> MachineSummary:
    """Stop accepting this machine's agent credential; its reporter goes on.
    Idempotent."""
    row = await credentials.revoke(db, machine_id, actor, utcnow())
    await db.commit()
    return await machine_summary(db, row, settings)


class AgentActionOut(BaseModel):
    """One row of the Machines page's action list. ``result`` can hold
    session output (the agent's report): show it as text, never as markup."""

    action_id: str
    kind: str
    state: str
    actor_kind: str
    actor_id: str
    session_id: str | None
    proposal_id: str | None
    params: dict[str, Any]
    created_at: datetime
    sent_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime
    result: dict[str, Any] | None
    error_code: str | None
    error_message: str | None


@router.get("/machines/{machine_id}/agent/actions", response_model=list[AgentActionOut])
async def list_agent_actions(
    machine_id: UrlText, db: Db, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[AgentActionOut]:
    """The machine's most recent agent actions, newest first."""
    if await db.get(Machine, machine_id) is None:
        raise NotFound("unknown machine")
    rows = await db.scalars(
        select(AgentAction)
        .where(AgentAction.machine_id == machine_id)
        .order_by(AgentAction.created_at.desc(), AgentAction.action_id.desc())
        .limit(limit)
    )
    return [AgentActionOut.model_validate(row, from_attributes=True) for row in rows]


class StartSessionIn(BaseModel):
    """What the panel may ask for. The folder is not here: it is always the
    one the machine reported for the project."""

    model_config = ConfigDict(extra="forbid")

    machine: Annotated[str, Field(min_length=1, max_length=100)]
    tool: Tool = "claude"
    prompt: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)] | None = None
    model: Annotated[str, Field(pattern=MODEL)] | None = None


@router.post(
    "/projects/{slug}/sessions",
    response_model=AgentActionOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_project_session_route(
    slug: UrlText, body: StartSessionIn, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> AgentActionOut:
    """Start a new session of the project on a machine, through its agent.

    Queued, not done: the action's row (the same as in the machine's action
    list) is answered with 202, and the session appears on the board once it
    runs. It starts in the folder of the project's latest session on that
    machine that reported one. Claude Code opens in a terminal (tmux) where
    the agent can, else it runs the prompt headless; OMP always opens in one.
    """
    row = await start_project_session(
        db,
        settings,
        actor=actor,
        slug=slug,
        machine_name=body.machine,
        tool=body.tool,
        prompt=body.prompt,
        model=body.model,
    )
    await db.commit()
    return AgentActionOut.model_validate(row, from_attributes=True)
