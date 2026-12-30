"""Machine credentials: enrollment tokens, reporter tokens and agent tokens.

How a machine joins:

1. In the panel, "Add machine" creates an **enrollment token**: single use,
   valid for 30 minutes, worth exactly one machine.
2. On the machine, the install command trades it (``POST /enroll``) for a
   **machine token**, which the reporter keeps in ``~/.beacon/token`` and
   sends as ``Authorization: Bearer`` with every event.
3. The panel lists machines and can revoke one; its token stops working on
   the next event.

A machine that runs ``beacon-agent`` has a second credential, the **agent
token**, which the operator issues (``agents/credentials.py``). It opens only
what the agent uses, the machine token everything else, and neither stands in
for the other. Enrolling a machine again replaces the machine token and keeps
the agent token; revoking the machine stops both.

Only SHA-256 hashes of tokens are stored, so a copy of the database does not
hand out working credentials. A fast hash is enough here (unlike passwords,
which need scrypt): these tokens are 32 random bytes, so there is nothing to
guess and no dictionary to try.

The shared ``BEACON_INGEST_SECRET`` (HMAC tokens, ``ingest/hmac_tokens.py``)
keeps working alongside this, for machines wired to Beacon v1, but only under
names no machine was ever enrolled with (``name_is_enrolled``).
"""

import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated

from pydantic import AfterValidator
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.errors import Conflict, NotFound
from beacon.ids import new_id
from beacon.ingest.redaction import one_line
from beacon.models import Enrollment, Machine
from beacon.realtime.bus import notify

ENROLLMENT_TTL = timedelta(minutes=30)
# last_seen_at is written at most this often per machine, so a busy machine
# does not turn every event into an extra UPDATE.
LAST_SEEN_RESOLUTION = timedelta(seconds=60)

ENROLLMENT_PREFIX = "be_"
MACHINE_PREFIX = "bm_"
AGENT_PREFIX = "ba_"

# Machine names end up in event payloads, tokens (`|` is the HMAC separator)
# and the reporter's env file. Enrollment enforces it; the audit log names a
# machine someone typed (a task's pin) only when it matches.
MACHINE_NAME = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,99}$"
MACHINE_NAME_RE = re.compile(MACHINE_NAME)

# The longest OS ("Ubuntu 24.04") and architecture ("arm64") stored for a machine. Both are
# shown on the Machines page as one plain line (``one_line``), whatever the machine sent.
OS_LIMIT = 100
ARCH_LIMIT = 32
OsText = Annotated[str | None, AfterValidator(lambda text: one_line(text, OS_LIMIT))]
ArchText = Annotated[str | None, AfterValidator(lambda text: one_line(text, ARCH_LIMIT))]


def new_token(prefix: str) -> str:
    # The prefix says what a leaked token is for; it also keeps machine tokens
    # from ever looking like an HMAC token ("v1.").
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def redeem_enrollment(
    db: AsyncSession,
    token: str,
    name: str,
    hostname: str | None,
    now: datetime,
    *,
    os_name: str | None,
    arch: str | None,
) -> tuple[Machine, str, list[str]] | None:
    """Use up an enrollment token and create the machine it was for.

    Returns the new machine, its token (the only time the token exists in
    clear) and the ids of the live machines of the same name it retired, or
    None if the token is unknown, used or expired. The caller commits.
    """
    # One atomic UPDATE claims the token: two simultaneous redemptions of the
    # same token cannot both succeed, because only one of them finds the row
    # with `used_at IS NULL`.
    claimed = (
        await db.execute(
            update(Enrollment)
            .where(
                Enrollment.token_hash == hash_token(token),
                Enrollment.used_at.is_(None),
                Enrollment.expires_at > now,
            )
            .values(used_at=now)
            .returning(Enrollment.enrollment_id)
        )
    ).one_or_none()
    if claimed is None:
        return None
    enrollment_id = claimed.enrollment_id

    # Re-installing a machine reuses its name: retire the old credential
    # rather than refusing, so "run the install command again" always works.
    # At most one is live (uq_machines_live_name).
    old = await db.scalar(
        select(Machine).where(Machine.name == name, Machine.revoked_at.is_(None)).with_for_update()
    )
    # The agent's credential and switch move to the new row: a new reporter
    # token must not stop the agent. Whoever enrolls does not learn the credential.
    agent_token_hash, agent_token_issued_at, agent_enabled = None, None, False
    if old is not None:
        agent_token_hash = old.agent_token_hash
        agent_token_issued_at = old.agent_token_issued_at
        agent_enabled = old.agent_enabled
        old.revoked_at = now
        old.agent_token_hash = None
        old.agent_token_issued_at = None
        await db.flush()  # before the INSERT: both the name and the hash are unique
    token_clear = new_token(MACHINE_PREFIX)
    machine = Machine(
        machine_id=new_id(),
        name=name,
        hostname=hostname,
        os=os_name,
        arch=arch,
        token_hash=hash_token(token_clear),
        enrolled_at=now,
        agent_token_hash=agent_token_hash,
        agent_token_issued_at=agent_token_issued_at,
        agent_enabled=agent_enabled,
    )
    db.add(machine)
    await db.flush()  # write the machine now so the enrollment can point at it
    await db.execute(
        update(Enrollment)
        .where(Enrollment.enrollment_id == enrollment_id)
        .values(machine_id=machine.machine_id)
    )
    return machine, token_clear, [old.machine_id] if old is not None else []


async def authenticate(db: AsyncSession, token: str) -> Machine | None:
    """The live machine this reporter token belongs to, or None (an agent token included)."""
    return await db.scalar(
        select(Machine).where(Machine.token_hash == hash_token(token), Machine.revoked_at.is_(None))
    )


async def authenticate_agent(db: AsyncSession, token: str) -> Machine | None:
    """The live machine whose agent this token belongs to, or None (a reporter token included)."""
    return await db.scalar(
        select(Machine).where(
            Machine.agent_token_hash == hash_token(token), Machine.revoked_at.is_(None)
        )
    )


async def lock_current(db: AsyncSession, machine_id: str) -> Machine:
    """The machine's row, locked, for a change to what it may do.

    Raises NotFound, and Conflict when the machine was enrolled again: its
    agent's credential and switch are on the new row then, so a revoke or a
    disable of the old one would report success and stop nothing."""
    row = await db.get(Machine, machine_id, with_for_update=True)
    if row is None:
        raise NotFound("unknown machine")
    if row.revoked_at is not None:
        live = select(Machine.machine_id).where(
            Machine.name == row.name, Machine.revoked_at.is_(None)
        )
        if await db.scalar(live) is not None:
            raise Conflict(f"{row.name} was enrolled again; change its current entry instead")
    return row


async def name_is_enrolled(db: AsyncSession, name: str) -> bool:
    """Whether a machine was ever enrolled under ``name``, revoked or not.

    Such a name is reserved for its machine token: the shared ingest secret
    (v1 tokens) may not speak for it, or anyone holding that secret could
    pose as the machine, and revoking it would not stop them."""
    found = await db.scalar(select(Machine.machine_id).where(Machine.name == name).limit(1))
    return found is not None


async def touch(db: AsyncSession, machine_id: str, now: datetime) -> None:
    """Record that the machine reported, at most once per LAST_SEEN_RESOLUTION.

    The very first report also tells open panels (a ``machine`` frame, sent
    when the caller commits), so an "Add machine" dialog can move on at once.
    """
    # One UPDATE does both jobs, on the hot path of every event. The subquery
    # reads the previous `last_seen_at` and locks the row (FOR UPDATE), so two
    # simultaneous first reports queue up: the second sees the first's write
    # and updates nothing, which means exactly one "first report".
    previous = (
        select(Machine.machine_id, Machine.last_seen_at.label("previous"))
        .where(Machine.machine_id == machine_id)
        .with_for_update()
        .subquery()
    )
    updated = (
        await db.execute(
            update(Machine)
            .where(
                Machine.machine_id == previous.c.machine_id,
                or_(
                    previous.c.previous.is_(None), previous.c.previous < now - LAST_SEEN_RESOLUTION
                ),
            )
            .values(last_seen_at=now)
            .returning(previous.c.previous)
        )
    ).one_or_none()
    # `updated` is None when nothing was written (reported recently); a row
    # whose previous value is NULL is the first report.
    if updated is not None and updated.previous is None:
        await notify(db, "machine", {"machine_id": machine_id, "change": "first_report"})


async def record_platform(
    db: AsyncSession, machine_id: str, os_name: str | None, arch: str | None
) -> None:
    """Store the OS and architecture a machine reported, when they differ from what is stored.

    A value the event did not carry keeps the stored one. The reporter sends both with every
    SessionStart; while nothing changed the UPDATE matches no row and writes nothing.
    """
    values = {column: value for column, value in (("os", os_name), ("arch", arch)) if value}
    if not values:
        return
    await db.execute(
        update(Machine)
        .where(
            Machine.machine_id == machine_id,
            # IS DISTINCT FROM: unlike `!=`, true when the stored value is NULL.
            or_(*(getattr(Machine, column).is_distinct_from(v) for column, v in values.items())),
        )
        .values(**values)
    )
