"""The machine agent's own credential: issued, replaced and revoked by the operator.

Separate from the reporter's machine token, so either can be replaced without
stopping the other. Only a person issues one (the panel login, or a shell in
the container): there is no way to trade the reporter's token for it, because
every session on the machine can read that token.
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, machines
from beacon.agents import dispatch
from beacon.agents.protocol import CLOSE_REVOKED
from beacon.agents.wake import request_close
from beacon.auth.principals import Principal
from beacon.errors import Conflict
from beacon.models import Machine
from beacon.realtime.bus import notify


async def issue(
    db: AsyncSession, machine_id: str, actor: Principal, now: datetime
) -> tuple[Machine, str]:
    """A new credential for the machine's agent, replacing the one it had.

    Returns the token, the only time it exists in clear. An agent connected
    with the old one is hung up on (4401) when the caller commits."""
    # Locked, so that two issues at once queue up: the last one's token works.
    row = await machines.lock_current(db, machine_id)
    if row.revoked_at is not None:
        raise Conflict("this machine is revoked; enroll it again first")
    replaced = row.agent_token_hash is not None
    token = machines.new_token(machines.AGENT_PREFIX)
    row.agent_token_hash = machines.hash_token(token)
    row.agent_token_issued_at = now
    audit.record(
        db,
        actor,
        "machine.agent_credential_issue",
        target=machine_id,
        payload={"name": row.name, "replaced": replaced},
        detail=audit.detail("replaced the old one" if replaced else None, name=row.name),
    )
    await request_close(db, machine_id, CLOSE_REVOKED)
    await notify(db, "agent", {"machine_id": machine_id, "change": "credential_issued"})
    return row, token


async def revoke(db: AsyncSession, machine_id: str, actor: Principal, now: datetime) -> Machine:
    """Stop accepting the machine's agent credential; its reporter goes on.
    Idempotent: with none issued, nothing changes. The caller commits."""
    row = await machines.lock_current(db, machine_id)
    if row.agent_token_hash is None:
        return row
    row.agent_token_hash = None
    row.agent_token_issued_at = None
    audit.record(
        db,
        actor,
        "machine.agent_credential_revoke",
        target=machine_id,
        payload={"name": row.name},
        detail=audit.detail(name=row.name),
    )
    await dispatch.refuse_open_for_machine(db, machine_id, now)
    await request_close(db, machine_id, CLOSE_REVOKED)
    await notify(db, "agent", {"machine_id": machine_id, "change": "credential_revoked"})
    return row
