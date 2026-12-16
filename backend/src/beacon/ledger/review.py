"""Human decisions about the ledger: the review queue and quarantine.

**Agents never write truth.** A decision an agent logs is a *proposal*; it
becomes a current decision only when the panel user accepts it here. Every
action is itself an append (the log stays append-only) plus an audit row:

* **accept**: appends a copy with ``status=accepted``, ``trust=human`` and
  ``supersedes=[proposal]``; the compacted view moves ``accepted_seq`` and
  clears the pending slot; the ``decision_accepted`` event fires (the KB
  link listens for it).
* **reject**: appends ``status=rejected`` superseding the proposal.
* **retract**: appends a ``retraction``; the entry stays stored but is
  hidden from agents. The panel user may retract anything; a session only
  its own non-decision entries (a decision is withdrawn by a human).
* **quarantine**: hides every entry of one machine or session, at once and
  for every reader but the panel, until lifted. Nothing is deleted.

**Acceptance listeners.** Other packages react to an acceptance inside the
same transaction (the KB link queues the ADR page): ``@on_accepted`` registers
``async def listener(db, project, accepted_entry)``. They run for an accept
from the review queue and for a decision the panel user records as
``accepted`` themselves (``record_entry``). A listener that raises rolls the
acceptance back, so listeners only record work for later; they never call
the network.

An archived project's ledger is read-only: accept, reject and retract are
refused there like an append (409 ``project_archived``).

``LedgerAction`` is an ``enum.StrEnum``: each member *is* a ``str`` (so it
can be passed wherever the audit log expects one, and compares equal to
``"ledger.accept"``), but the set of actions is closed and typo-proof.
"""

import re
import secrets as random_ids
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, secret_scan
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden, Invalid, NotFound, Unprocessable
from beacon.ledger import append, events, queries
from beacon.ledger.append import Appended
from beacon.ledger.schema import DECIDABLE, MAX_SUMMARY, EntryIn
from beacon.models import AuditEntry, LedgerQuarantine, Project
from beacon.registry import Registry, qualified_name

MAX_REASON = 500

AcceptListener = Callable[[AsyncSession, Project, queries.Entry], Awaitable[None]]
# By the listener's qualified name, in registration order.
_accept_listeners: Registry[str, AcceptListener] = Registry("acceptance listener")


def on_accepted(listener: AcceptListener) -> AcceptListener:
    """Register a function to run (in the same transaction) whenever the
    panel user accepts a decision or convention."""
    return _accept_listeners.add(qualified_name(listener), listener)


async def _accepted(db: AsyncSession, project: Project, accepted: queries.Entry) -> None:
    for listener in _accept_listeners.values():
        await listener(db, project, accepted)


async def record_entry(
    db: AsyncSession,
    principal: Principal,
    project: Project,
    entry: EntryIn,
    *,
    settings: Settings,
) -> Appended:
    """Append a client's entry (``append.append_entry``). The panel user's own
    decision or convention recorded as ``accepted`` is an acceptance too, so
    the listeners run for it (it gets its ADR page like one accepted from
    the queue). An agent's never is: it is stored as a proposal."""
    result = await append.append_entry(db, principal, project, entry, settings=settings)
    stored = result.entry
    if (
        not result.duplicate
        and stored.trust == "human"
        and stored.type in DECIDABLE
        and stored.status == "accepted"
    ):
        await _accepted(db, project, stored)
    return result


class LedgerAction(StrEnum):
    ACCEPT = "ledger.accept"
    REJECT = "ledger.reject"
    RETRACT = "ledger.retract"
    QUARANTINE = "ledger.quarantine"
    LIFT = "ledger.quarantine_lift"


def _one_line(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _reason_given(reason: str | None) -> str | None:
    """What an audit detail says about a human's reason: that there was one."""
    return "reason given" if _one_line(reason) else None


def _require_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the panel user can decide about the ledger")


async def _entry(db: AsyncSession, project: Project, entry_id: str) -> queries.Entry:
    entry = await queries.get_entry(
        db,
        project.project_id,
        entry_id.strip().upper(),
        now=utcnow(),
        include_private=True,
        include_hidden=True,
    )
    if entry is None:
        raise NotFound(f"no entry {entry_id!r} in {project.slug!r}")
    return entry


async def _decide(
    db: AsyncSession,
    actor: Principal,
    project: Project,
    entry_id: str,
    reason: str | None,
    *,
    status: str,
    action: LedgerAction,
) -> Appended:
    _require_human(actor)
    append.check_writable(project)
    # The counter lock first, then everything the decision depends on is read:
    # a state read before the lock can be stale by the time it is granted (a
    # retraction that was holding it, say). It also makes "look for an existing
    # verdict" safe: two requests that both saw "no verdict yet" would
    # otherwise both append one (and an accepted copy queues an ADR page).
    next_seq = await append.lock_counter(db, project.project_id)
    proposal = await _entry(db, project, entry_id)
    if proposal.type not in DECIDABLE or proposal.status != "proposed":
        raise Conflict(f"#{proposal.seq} is not a proposed decision or convention")
    if proposal.retracted:
        raise Conflict(f"#{proposal.seq} was retracted", code="entry_retracted")
    # An append-only row cannot say "decided", so look for the verdict entry
    # that supersedes it.
    if await queries.verdicts(
        db,
        project.project_id,
        [proposal.id],
        include_private=True,
        up_to_seq=next_seq,
        include_hidden=True,
    ):
        raise Conflict(f"#{proposal.seq} was already decided", code="already_decided")
    result = await append.append_as(
        db,
        actor,
        project.project_id,
        {
            "type": proposal.type,
            "subject": proposal.subject,
            "status": status,
            "summary": proposal.summary,
            "body": proposal.body,
            "supersedes": [proposal.id],
            "derived_from": [proposal.id],
            "confidence": proposal.confidence,
            "visibility": proposal.visibility,
        },
    )
    audit.record(
        db,
        actor,
        action,
        target=f"{project.project_id}:{proposal.id}",
        payload={"proposal": proposal.id, "entry": result.entry.id, "reason": _one_line(reason)},
        # Never the reason itself: it is free text, and audit rows outlive it.
        detail=audit.detail(_reason_given(reason), seq=proposal.seq, type=proposal.type),
    )
    if status == "accepted":
        await _accepted(db, project, result.entry)
    return result


async def accept(
    db: AsyncSession, actor: Principal, project: Project, entry_id: str, reason: str | None = None
) -> Appended:
    return await _decide(
        db, actor, project, entry_id, reason, status="accepted", action=LedgerAction.ACCEPT
    )


async def reject(
    db: AsyncSession, actor: Principal, project: Project, entry_id: str, reason: str | None = None
) -> Appended:
    return await _decide(
        db, actor, project, entry_id, reason, status="rejected", action=LedgerAction.REJECT
    )


async def retract(
    db: AsyncSession, actor: Principal, project: Project, entry_id: str, reason: str | None = None
) -> Appended:
    append.check_scope(actor, project)
    append.check_writable(project)
    target = await _entry(db, project, entry_id)
    if actor.kind != "human":
        if target.session_id is None or target.session_id != actor.session_id:
            raise Forbidden("a session can retract only its own entries")
        if target.type in DECIDABLE:
            raise Forbidden("decisions and conventions are retracted by a human, in the panel")
    if target.type == "retraction":
        raise Conflict("a retraction cannot be retracted; write a new entry instead")
    if target.retracted:
        raise Conflict(f"#{target.seq} is already retracted", code="entry_retracted")
    reason = _one_line(reason)[:MAX_REASON]
    # The reason becomes part of an entry, so it passes the same scanner.
    rule = secret_scan.scan([reason], secret_scan.ENTRY_RULES)
    if rule is not None:
        raise Unprocessable(
            f"the reason looks like it contains a secret (rule {rule.name!r})",
            code="secret_detected",
        )
    summary = f"Retracted #{target.seq}" + (f": {reason}" if reason else "")
    result = await append.append_as(
        db,
        actor,
        project.project_id,
        {
            "type": "retraction",
            "summary": summary[:MAX_SUMMARY],
            "supersedes": [target.id],
            "visibility": target.visibility,
        },
    )
    audit.record(
        db,
        actor,
        LedgerAction.RETRACT,
        target=f"{project.project_id}:{target.id}",
        payload={"entry": target.id, "retraction": result.entry.id, "reason": reason},
        detail=audit.detail(_reason_given(reason), seq=target.seq),
    )
    return result


async def quarantine(
    db: AsyncSession,
    actor: Principal,
    *,
    project: Project | None,
    source_kind: str,
    source_id: str,
    reason: str,
) -> LedgerQuarantine:
    """Hide a machine's or a session's entries (in one project, or in all)."""
    _require_human(actor)
    if source_kind not in ("machine", "session"):
        raise Invalid("source_kind is 'machine' or 'session'")
    project_id = project.project_id if project is not None else None
    live = await db.scalar(
        select(LedgerQuarantine.quarantine_id).where(
            LedgerQuarantine.project_id.is_not_distinct_from(project_id),
            LedgerQuarantine.source_kind == source_kind,
            LedgerQuarantine.source_id == source_id,
            LedgerQuarantine.lifted_at.is_(None),
        )
    )
    if live is not None:
        raise Conflict("that source is already quarantined there")
    row = LedgerQuarantine(
        quarantine_id=random_ids.token_hex(8),
        project_id=project_id,
        source_kind=source_kind,
        source_id=source_id,
        reason=_one_line(reason)[:MAX_REASON],
        created_at=utcnow(),
    )
    db.add(row)
    await db.flush()
    audit.record(
        db,
        actor,
        LedgerAction.QUARANTINE,
        target=row.quarantine_id,
        payload={"project_id": project_id, "source_kind": source_kind, "source_id": source_id},
        detail=audit.detail(_reason_given(reason), source_kind=source_kind),
    )
    await events.announce(db, project_id, None, events.QUARANTINE)
    return row


async def lift(db: AsyncSession, actor: Principal, quarantine_id: str) -> LedgerQuarantine:
    _require_human(actor)
    row = await db.get(LedgerQuarantine, quarantine_id)
    if row is None:
        raise NotFound(f"no quarantine {quarantine_id!r}")
    if row.lifted_at is not None:
        raise Conflict("that quarantine was already lifted")
    row.lifted_at = utcnow()
    audit.record(db, actor, LedgerAction.LIFT, target=row.quarantine_id)
    await events.announce(db, row.project_id, None, events.QUARANTINE)
    return row


@dataclass(frozen=True, slots=True)
class QuarantineNote:
    """Why, since when and by whom an entry's source is quarantined."""

    reason: str
    at: datetime
    # The actor kind of the audit row that made it; None when there is none
    # (a row written outside ``quarantine``).
    by: str | None


class Sourced(Protocol):
    """What wrote an entry (a ledger ``Entry``, the entry of a chunk)."""

    @property
    def machine_id(self) -> str | None: ...

    @property
    def session_id(self) -> str | None: ...


async def quarantine_notes[K](
    db: AsyncSession, project_id: str, sources: Mapping[K, Sourced]
) -> dict[K, QuarantineNote]:
    """For each source with a live quarantine on its machine or session (in
    the project or in every project), that quarantine; the oldest one when
    several apply. Pass only the entries flagged ``quarantined``: one query
    for all of them, none when there are none."""
    machines = {s.machine_id for s in sources.values() if s.machine_id is not None}
    sessions = {s.session_id for s in sources.values() if s.session_id is not None}
    if not machines and not sessions:
        return {}
    q = LedgerQuarantine
    made_by = and_(
        AuditEntry.target == q.quarantine_id, AuditEntry.action == LedgerAction.QUARANTINE
    )
    rows = await db.execute(
        select(q.source_kind, q.source_id, q.reason, q.created_at, AuditEntry.actor_kind)
        .outerjoin(AuditEntry, made_by)
        .where(
            q.lifted_at.is_(None),
            or_(q.project_id.is_(None), q.project_id == project_id),
            or_(
                and_(q.source_kind == "machine", q.source_id.in_(machines)),
                and_(q.source_kind == "session", q.source_id.in_(sessions)),
            ),
        )
        .order_by(q.created_at.desc())
    )
    # Newest first, so a source's oldest quarantine is the one written last.
    live: dict[tuple[str, str | None], QuarantineNote] = {
        (kind, ref): QuarantineNote(reason, at, by) for kind, ref, reason, at, by in rows
    }
    notes: dict[K, QuarantineNote] = {}
    for key, source in sources.items():
        candidates = (
            live.get(("machine", source.machine_id)),
            live.get(("session", source.session_id)),
        )
        found = [note for note in candidates if note is not None]
        if found:
            notes[key] = min(found, key=lambda note: note.at)
    return notes
