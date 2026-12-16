"""Machines: enrollment from the panel, redemption from the machine, revocation."""

import re
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import and_, func, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, machines
from beacon.agents import dispatch, presence
from beacon.agents.presence import AgentStatus
from beacon.agents.protocol import CLOSE_REVOKED
from beacon.agents.wake import request_close
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.api.schemas import StatusCounts
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.status import SessionStatus
from beacon.errors import Invalid
from beacon.ids import new_id
from beacon.ingest.redaction import optional_line
from beacon.models import AgentConnection, AgentSession, Enrollment, Machine, Project, Timestamp
from beacon.realtime.bus import notify

# Panel routes (cookie) and machine routes (token or nothing) are separate
# routers so the login requirement cannot be forgotten on one panel route.
panel = APIRouter(tags=["machines"], dependencies=[CurrentUser])
public = APIRouter(tags=["machines"])

# What a base URL may look like before it is pasted into a shell command.
# Deliberately strict: no quotes, spaces or `$`, so the generated command and
# install script cannot be turned into a different command.
SAFE_URL = re.compile(
    r"https?://(?:[A-Za-z0-9.\-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?(?:/[A-Za-z0-9._~\-/]*)?"
)


def base_url(request: Request, settings: Settings) -> str:
    url = (settings.public_url or str(request.base_url)).rstrip("/")
    if not SAFE_URL.fullmatch(url):
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"cannot build an install command for {url!r}; set BEACON_PUBLIC_URL",
        )
    return url


class EnrollmentCreate(BaseModel):
    # Where the machine reaches Beacon, when that differs from BEACON_PUBLIC_URL
    # (an IP address, say, when the machine cannot resolve or trust the name).
    base_url: str | None = Field(default=None, max_length=300)


def _install_command(url: str, token: str, *, custom: bool) -> str:
    command = f"curl -fsSL {url}/install.sh | "
    if custom:
        # The script is generated for BEACON_PUBLIC_URL when that is set, which
        # may be an address this machine cannot reach (or trust): tell the
        # script where it was really fetched from.
        command += f"BEACON_INSTALL_URL='{url}' "
    return command + f"sh -s -- {token}"


class EnrollmentCreated(BaseModel):
    # Follow the enrollment with GET /api/enrollments/{enrollment_id}.
    enrollment_id: str
    token: str
    expires_at: datetime
    # The address the command uses: the typed one, else BEACON_PUBLIC_URL or
    # the one this request came in on.
    base_url: str
    command: str


class SessionCounts(BaseModel):
    """What a machine's sessions are doing now."""

    # A field per status, zero when none.
    by_status: StatusCounts
    # Sessions that are not done.
    live: int
    # Live sessions quiet for longer than their project's threshold (the
    # server default when they have no project), as the sessions list says.
    stale: int


class MachineSummary(BaseModel):
    machine_id: str
    name: str
    hostname: str | None
    enrolled_at: datetime
    last_seen_at: datetime | None
    revoked_at: datetime | None
    # What the reporter says the machine runs ("macOS 15.1", "arm64"); None until a
    # reporter that sends it enrolls or starts a session. Reported by the machine itself:
    # plain text, shown as it is.
    os: str | None
    arch: str | None
    # The machine agent (PLAN-009): opt-in, presence, what it can do.
    agent: AgentStatus
    # The distinct `tool` values this machine's sessions reported, sorted.
    # Sessions belong to a machine by *name* (the one their events carry), so a
    # revoked machine and the machine that re-enrolled under its name share them.
    tools: list[str]
    sessions: SessionCounts


class EnrollmentStatus(BaseModel):
    """Where an enrollment stands. Never the token or its hash."""

    expires_at: datetime
    # When the install command was run; None while it still can be.
    used_at: datetime | None
    # The machine it created: present from redemption on, and its
    # `last_seen_at` is set once it has reported.
    machine: MachineSummary | None


class _Rollup(BaseModel):
    tools: list[str] = []
    sessions: SessionCounts


def _empty_rollup() -> _Rollup:
    return _Rollup(sessions=SessionCounts(by_status=StatusCounts.build({}), live=0, stale=0))


async def _session_rollups(
    db: AsyncSession, names: list[str], default_stale: timedelta
) -> dict[str, _Rollup]:
    """Tools and session counts for machines, by machine name, in one query
    however many machines there are."""
    if not names:
        return {}
    # The same rule as `domain.status.is_stale`, written in SQL so the database
    # counts instead of sending every session: a project's own threshold, else
    # the default; a done session is never stale.
    threshold = func.coalesce(Project.stale_after_seconds * timedelta(seconds=1), default_stale)
    stale = and_(
        AgentSession.status != SessionStatus.DONE,
        AgentSession.last_event_received_at < literal(utcnow(), Timestamp) - threshold,
    )
    rows = await db.execute(
        select(
            AgentSession.machine,
            AgentSession.tool,
            AgentSession.status,
            func.count(),
            func.count().filter(stale),
        )
        # LEFT JOIN: a session without a project still counts.
        .outerjoin(Project, Project.project_id == AgentSession.project_id)
        .where(AgentSession.machine.in_(names))
        .group_by(AgentSession.machine, AgentSession.tool, AgentSession.status)
    )
    tools: dict[str, set[str]] = {}
    by_status: dict[str, dict[SessionStatus, int]] = {}
    stale_counts: dict[str, int] = {}
    for machine, tool, session_status, count, stale_count in rows:
        tools.setdefault(machine, set()).add(tool)
        by_status.setdefault(machine, {})[session_status] = (
            by_status.get(machine, {}).get(session_status, 0) + count
        )
        stale_counts[machine] = stale_counts.get(machine, 0) + stale_count
    return {
        machine: _Rollup(
            tools=sorted(tools[machine]),
            sessions=SessionCounts(
                by_status=StatusCounts.build(counts),
                live=sum(n for st, n in counts.items() if st is not SessionStatus.DONE),
                stale=stale_counts[machine],
            ),
        )
        for machine, counts in by_status.items()
    }


def _summary(
    row: Machine,
    conn: AgentConnection | None,
    settings: Settings,
    now: datetime,
    rollup: _Rollup | None = None,
) -> MachineSummary:
    rollup = rollup or _empty_rollup()
    return MachineSummary(
        machine_id=row.machine_id,
        name=row.name,
        hostname=row.hostname,
        enrolled_at=row.enrolled_at,
        last_seen_at=row.last_seen_at,
        revoked_at=row.revoked_at,
        os=row.os,
        arch=row.arch,
        agent=AgentStatus.build(row, conn, now, settings.agent_enabled),
        tools=rollup.tools,
        sessions=rollup.sessions,
    )


async def machine_summary(db: AsyncSession, row: Machine, settings: Settings) -> MachineSummary:
    conns = await presence.connections(db, [row.machine_id])
    rollups = await _session_rollups(db, [row.name], settings.stale_after)
    return _summary(row, conns.get(row.machine_id), settings, utcnow(), rollups.get(row.name))


@panel.post("/enrollments", response_model=EnrollmentCreated, status_code=201)
async def create_enrollment(
    request: Request,
    db: Db,
    settings: SettingsDep,
    actor: HumanPrincipal,
    body: EnrollmentCreate | None = None,
) -> EnrollmentCreated:
    """A single-use invitation for one machine, and the command that uses it.

    The token is an argument to `sh`, not part of the URL, so it does not end
    up in proxy access logs.
    """
    custom = body.base_url.strip().rstrip("/") if body and body.base_url else ""
    # An address the user typed is checked like any other before it is pasted
    # into a shell command; the default (BEACON_PUBLIC_URL or the request's) is
    # only built when it is needed.
    if custom and not SAFE_URL.fullmatch(custom):
        raise Invalid("not a usable address: use http(s)://host[:port][/path], no spaces or quotes")
    url = custom or base_url(request, settings)
    now = utcnow()
    token = machines.new_token(machines.ENROLLMENT_PREFIX)
    enrollment = Enrollment(
        enrollment_id=new_id(),
        token_hash=machines.hash_token(token),
        created_at=now,
        expires_at=now + machines.ENROLLMENT_TTL,
    )
    db.add(enrollment)
    audit.record(
        db,
        actor,
        "machine.enrollment_create",
        target=enrollment.enrollment_id,
        detail=audit.detail(valid_minutes=int(machines.ENROLLMENT_TTL.total_seconds() // 60)),
    )
    await db.commit()
    return EnrollmentCreated(
        enrollment_id=enrollment.enrollment_id,
        token=token,
        expires_at=enrollment.expires_at,
        base_url=url,
        command=_install_command(url, token, custom=bool(custom)),
    )


@panel.get("/enrollments/{enrollment_id}", response_model=EnrollmentStatus)
async def get_enrollment(
    enrollment_id: UrlText, db: Db, settings: SettingsDep, _actor: HumanPrincipal
) -> EnrollmentStatus:
    """Has the install command been run, and has its machine reported yet?
    The "Add machine" dialog polls this (and also hears `machine` frames)."""
    enrollment = await db.get(Enrollment, enrollment_id)
    if enrollment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown enrollment")
    machine = None
    if enrollment.machine_id is not None:
        row = await db.get(Machine, enrollment.machine_id)
        if row is not None:
            machine = await machine_summary(db, row, settings)
    return EnrollmentStatus(
        expires_at=enrollment.expires_at, used_at=enrollment.used_at, machine=machine
    )


@panel.get("/machines", response_model=list[MachineSummary])
async def list_machines(db: Db, settings: SettingsDep) -> list[MachineSummary]:
    """Live machines first, then revoked ones; newest enrollment first."""
    rows = list(
        await db.scalars(
            select(Machine).order_by(Machine.revoked_at.is_not(None), Machine.enrolled_at.desc())
        )
    )
    conns = await presence.connections(db, [row.machine_id for row in rows])
    rollups = await _session_rollups(db, [row.name for row in rows], settings.stale_after)
    now = utcnow()
    return [
        _summary(row, conns.get(row.machine_id), settings, now, rollups.get(row.name))
        for row in rows
    ]


@panel.post("/machines/{machine_id}/revoke", response_model=MachineSummary)
async def revoke_machine(
    machine_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> MachineSummary:
    """Stop accepting this machine's token. Idempotent; the first revocation
    time is kept."""
    row = await db.get(Machine, machine_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown machine")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        audit.record(
            db,
            actor,
            "machine.revoke",
            target=machine_id,
            payload={"name": row.name},
            detail=audit.detail(name=row.name),
        )
        # Nothing queued for it is sent any more, and its agent socket, if
        # any, closes when this commits (4401).
        await dispatch.refuse_open_for_machine(db, machine_id, row.revoked_at)
        await request_close(db, machine_id, CLOSE_REVOKED)
        await notify(db, "machine", {"machine_id": machine_id, "change": "revoked"})
        await db.commit()
    return await machine_summary(db, row, settings)


class EnrollRequest(BaseModel):
    token: str = Field(max_length=200)
    machine: str = Field(pattern=machines.MACHINE_NAME)
    # Shown on the Machines page: one line, like the short fields of an event (`single_line`).
    hostname: Annotated[str | None, Field(max_length=255), AfterValidator(optional_line)] = None
    # Sent by newer reporters. Extra fields are allowed, so an older server ignores these
    # (as every server ignores the "tool" v1 reporters send). Cleaned and cut, never refused.
    os: machines.OsText = None
    arch: machines.ArchText = None


class EnrollResponse(BaseModel):
    machine_id: str
    machine: str
    token: str


@public.post("/enroll", response_model=EnrollResponse)
async def enroll(body: EnrollRequest, db: Db) -> EnrollResponse:
    """Trade an enrollment token for this machine's own reporter token."""
    try:
        redeemed = await machines.redeem_enrollment(
            db,
            body.token,
            body.machine,
            body.hostname,
            utcnow(),
            os_name=body.os,
            arch=body.arch,
        )
        if redeemed is None:
            # One message for unknown, used and expired: telling them apart
            # would only help someone guessing tokens.
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "invalid, already used or expired enrollment token"
            )
        machine, token, retired = redeemed
        # The new machine is the actor: it is the one that just proved itself.
        actor = Principal(
            kind="machine",
            id=machine.machine_id,
            machine_id=machine.machine_id,
            machine_name=machine.name,
        )
        for old_id in retired:
            audit.record(
                db,
                actor,
                "machine.revoke",
                target=old_id,
                payload={"name": machine.name},
                detail=audit.detail("replaced by a new enrollment", name=machine.name),
            )
            await dispatch.refuse_open_for_machine(db, old_id, machine.enrolled_at)
            await request_close(db, old_id, CLOSE_REVOKED)
            await notify(db, "machine", {"machine_id": old_id, "change": "revoked"})
        audit.record(
            db,
            actor,
            "machine.enroll",
            target=machine.machine_id,
            payload={"name": machine.name, "hostname": machine.hostname},
            # Not the hostname: the machine reports it, free text.
            detail=audit.detail(name=machine.name, replaced=len(retired) or None),
        )
        await notify(db, "machine", {"machine_id": machine.machine_id, "change": "enrolled"})
        await db.commit()
    except IntegrityError:
        # Another enrollment took the same name at the same moment (partial
        # unique index uq_machines_live_name). Rolling back also un-uses the
        # enrollment token, so this one can simply be tried again.
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "another machine with this name is enrolling; try again"
        ) from None
    return EnrollResponse(machine_id=machine.machine_id, machine=machine.name, token=token)


class MachineIdentity(BaseModel):
    machine_id: str
    machine: str


@public.get("/machine", response_model=MachineIdentity)
async def whoami(db: Db, authorization: Annotated[str | None, Header()] = None) -> MachineIdentity:
    """Who a machine token belongs to. The installer calls this to prove the
    machine can report, without posting a fake event."""
    scheme, _, token = (authorization or "").partition(" ")
    machine = await machines.authenticate(db, token) if scheme.lower() == "bearer" else None
    if machine is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or revoked machine token")
    return MachineIdentity(machine_id=machine.machine_id, machine=machine.name)
