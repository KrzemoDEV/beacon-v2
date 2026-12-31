"""Asking for a summary, reading one, and the state changes the worker's job
makes (``tldr.jobs``).

One row per text. The panel asks with every click: a summary of the text as it
is now is answered from the row, for nothing; a new or a changed text, a failed
summary, or an explicit "again" queues a generation.

**Nobody writes over a newer one.** Requests for one text take turns (an
advisory lock on its name), and a job stores its answer only while the row still
runs with the hash the job read, so a late one changes nothing.

As elsewhere, nothing here commits; only the operator asks.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.ai import roles
from beacon.auth.principals import Principal
from beacon.board.tasks import Ident
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.tldrs import OPEN_TLDR_STATUSES, TldrKind, TldrStatus
from beacon.errors import Conflict, Forbidden, NotFound, TooManyRequests
from beacon.ids import new_id
from beacon.ingest.redaction import cut
from beacon.models import AuditEntry, Job, Tldr
from beacon.realtime.bus import notify
from beacon.tldr import sources
from beacon.tldr.content import MAX_ERROR_CHARS, TldrContent, without_verdict
from beacon.tldr.sources import Source
from beacon.worker.jobs import enqueue, is_open

JOB: Final = "tldr_generate"
# The audit action of a requested generation; the hourly limit counts them.
GENERATE_ACTION: Final = "tldr.generate"
# A generation whose job is gone counts as lost after this long.
STALE_AFTER: Final = timedelta(minutes=10)
# A summary is cheap to write again.
RETENTION: Final = timedelta(days=30)
# How many summaries one run of ``delete_gone`` looks at.
GONE_BATCH: Final = 500

AI_OFF: Final = "AI is off (BEACON_AI_BASE_URL is not set)"
LOST: Final = "writing the summary did not finish; try again"
RATE_LIMITED: Final = "over {} summaries an hour (BEACON_TLDR_PER_HOUR); wait a while"


class TldrRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: TldrKind
    # Which text of that kind (``domain/tldrs.py``); never the text itself.
    ref: Ident
    # Write it again although the text is the same.
    regenerate: bool = False


@dataclass(frozen=True, slots=True)
class Shown:
    """A summary as its reader gets it."""

    row: Tldr
    content: TldrContent | None
    # The text changed since the summary was asked for.
    stale: bool


def show(row: Tldr, source: Source) -> Shown:
    """``row`` beside its text as it is now. The text may have come up for a
    verdict since it was summarized (a task that went into review)."""
    content = None if row.content is None else TldrContent.model_validate(row.content)
    if content is not None and source.judged:
        content = without_verdict(content)
    return Shown(row=row, content=content, stale=source.sha != row.inputs_sha)


async def request(
    db: AsyncSession, actor: Principal, wanted: TldrRequest, *, settings: Settings
) -> Shown:
    """The summary of the text as it is now: the stored one, the one being
    written, or one queued by this call (the caller commits).

    Raises:
        Forbidden: not the operator.
        NotFound: there is no such text, or none a model may read.
        Conflict: AI is off (``ai_off``).
        TooManyRequests: over the hourly limit (``tldr_rate_limited``).
    """
    _check_human(actor)
    # First the lock, then everything that is decided from: two clicks at once
    # would both find no row.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.tldr'), hashtext(:name))"),
        {"name": f"{wanted.kind.value}:{wanted.ref}"},
    )
    row = await db.scalar(
        select(Tldr)
        .where(Tldr.kind == wanted.kind.value, Tldr.ref == wanted.ref)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    # Read once nothing is waited for any more: the text may have changed meanwhile.
    source = await sources.read(db, wanted.kind, wanted.ref)
    if row is not None and not await _is_lost(db, row):
        if row.status == TldrStatus.QUEUED.value:
            # Its job reads the text when it starts: this one, not the older one.
            row.inputs_sha = source.sha
            return show(row, source)
        same = row.inputs_sha == source.sha
        if same and row.status == TldrStatus.RUNNING.value:
            return show(row, source)
        if same and row.status == TldrStatus.DONE.value and not wanted.regenerate:
            return show(row, source)
    if not settings.ai_enabled:
        raise Conflict(AI_OFF, code="ai_off")
    model = await roles.model_for_role(db, settings, roles.TLDR_WRITER)
    if model is None:
        raise Conflict(AI_OFF, code="ai_off")
    await _check_rate(db, actor, settings)
    if row is None:
        row = Tldr(tldr_id=new_id(), kind=wanted.kind.value, ref=wanted.ref)
        db.add(row)
    row.inputs_sha = source.sha
    row.status = TldrStatus.QUEUED.value
    row.model = model
    row.content = None
    row.error = None
    row.created_at = utcnow()
    row.started_at = None
    row.finished_at = None
    await db.flush()
    # One attempt: a failed one says why, and the operator asks again.
    await enqueue(db, JOB, {"tldr_id": row.tldr_id}, max_attempts=1)
    audit.record(
        db,
        actor,
        GENERATE_ACTION,
        target=row.tldr_id,
        payload={"kind": row.kind, "ref": row.ref, "model": model},
        detail=audit.detail(kind=row.kind, model=model, again=wanted.regenerate),
    )
    await announce(db, row)
    return show(row, source)


async def get(db: AsyncSession, tldr_id: str) -> Shown:
    """The summary as it is shown.

    Raises:
        NotFound: no such summary, or its text is gone.
    """
    row = await db.get(Tldr, tldr_id, populate_existing=True)
    if row is None:
        raise NotFound(f"no summary {tldr_id!r}")
    return show(row, await sources.read(db, TldrKind(row.kind), row.ref))


def _check_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the operator asks for summaries")


async def _check_rate(db: AsyncSession, actor: Principal, settings: Settings) -> None:
    """Refuse a generation over ``tldr_per_hour`` in the last hour, counted from
    the audit log as for the specs (``specs.service``): a stored summary and a
    refused request wrote no row."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.tldr_rate'), hashtext(:who))"),
        {"who": f"{actor.kind}:{actor.id}"},
    )
    asked = await db.scalar(
        select(func.count())
        .select_from(AuditEntry)
        .where(
            AuditEntry.action == GENERATE_ACTION,
            AuditEntry.actor_kind == actor.kind,
            AuditEntry.actor_id == actor.id,
            AuditEntry.at > utcnow() - timedelta(hours=1),
        )
    )
    limit = settings.tldr_per_hour
    if asked is not None and asked >= limit:
        raise TooManyRequests(RATE_LIMITED.format(limit), code="tldr_rate_limited")


async def announce(db: AsyncSession, row: Tldr) -> None:
    """Tell open panels, once the transaction commits. Ids only."""
    await notify(db, "tldr", {"tldr_id": row.tldr_id, "status": row.status})


# --- the job's state changes ----------------------------------------------------------------


async def _locked(db: AsyncSession, tldr_id: str) -> Tldr | None:
    return await db.get(Tldr, tldr_id, with_for_update=True, populate_existing=True)


async def begin(db: AsyncSession, tldr_id: str) -> tuple[str, Source] | None:
    """Mark the summary as being written; the model and the text to write it
    from, as it is now. None: nothing to do (written, or gone)."""
    row = await _locked(db, tldr_id)
    if row is None or row.status != TldrStatus.QUEUED.value:
        return None
    try:
        source = await sources.read(db, TldrKind(row.kind), row.ref)
    except NotFound as exc:
        await _end(db, row, error=exc.message)
        return None
    row.inputs_sha = source.sha
    row.status = TldrStatus.RUNNING.value
    row.started_at = utcnow()
    await announce(db, row)
    return row.model, source


async def finish(
    db: AsyncSession,
    tldr_id: str,
    sha: str,
    *,
    content: TldrContent | None = None,
    error: str | None = None,
) -> None:
    """Store what came of the text with this ``sha``; nothing when the row is
    about another one by now."""
    row = await _locked(db, tldr_id)
    if row is None or row.status != TldrStatus.RUNNING.value or row.inputs_sha != sha:
        return
    await _end(db, row, content=content, error=error)


async def _end(
    db: AsyncSession, row: Tldr, *, content: TldrContent | None = None, error: str | None = None
) -> None:
    row.status = (TldrStatus.FAILED if content is None else TldrStatus.DONE).value
    row.content = None if content is None else content.model_dump()
    row.error = None if error is None else cut(error, MAX_ERROR_CHARS)
    row.finished_at = utcnow()
    await announce(db, row)


# --- housekeeping ---------------------------------------------------------------------------


def _lost_condition() -> ColumnElement[bool]:
    """Its worker gave up on it (it died on the only attempt), or it made no
    progress for long, and no job is left to make any. While its job waits, it is
    only slow."""
    own_job = Job.payload["tldr_id"].astext == Tldr.tldr_id
    progress = func.coalesce(Tldr.started_at, Tldr.created_at)
    # A failed job of an earlier generation says nothing about this one.
    given_up = exists().where(
        Job.kind == JOB, own_job, Job.failed_at.is_not(None), Job.created_at >= Tldr.created_at
    )
    return and_(
        Tldr.status.in_(OPEN_TLDR_STATUSES),
        or_(progress < utcnow() - STALE_AFTER, given_up),
        ~is_open(JOB, own_job),
    )


async def _is_lost(db: AsyncSession, row: Tldr) -> bool:
    found = await db.scalar(
        select(Tldr.tldr_id).where(Tldr.tldr_id == row.tldr_id, _lost_condition())
    )
    return found is not None


async def fail_lost(db: AsyncSession) -> int:
    """Fail the generations nobody will finish; returns how many."""
    lost = list(await db.scalars(select(Tldr).where(_lost_condition()).with_for_update()))
    for row in lost:
        await _end(db, row, error=LOST)
    return len(lost)


async def delete_old(db: AsyncSession) -> int:
    """Delete the summaries asked for longer ago than ``RETENTION``; returns how many."""
    deleted = await db.execute(
        delete(Tldr).where(Tldr.created_at < utcnow() - RETENTION).returning(Tldr.tldr_id)
    )
    # nosemgrep: len-all-count -- counts RETURNING rows
    return len(deleted.all())


async def delete_gone(db: AsyncSession) -> int:
    """Delete the summaries whose text is gone, or none a model may read any more
    (``sources.read`` refuses it); returns how many. A random batch, so every row's
    turn comes however many there are. One that is being written is its job's to fail."""
    settled = Tldr.status.not_in(OPEN_TLDR_STATUSES)
    rows = await db.execute(
        select(Tldr.tldr_id, Tldr.kind, Tldr.ref)
        .where(settled)
        .order_by(func.random())
        .limit(GONE_BATCH)
    )
    gone: list[str] = []
    for tldr_id, kind, ref in rows.all():
        try:
            await sources.read(db, TldrKind(kind), ref)
        except NotFound:
            gone.append(tldr_id)
    await db.execute(delete(Tldr).where(Tldr.tldr_id.in_(gone), settled))
    return len(gone)
