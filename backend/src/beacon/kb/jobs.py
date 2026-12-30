"""The KB link's worker jobs.

* ``kb.poll`` (every 60 s): the poller, scheduled only when ``BEACON_KB_URL``
  is set. ``poll_now`` queues one at once ("Re-read now").
* ``kb.write`` (every 5 min): the Beacon-owned ``80-Agents/`` pages,
  scheduled only when ``BEACON_KB_WRITE_URL`` is set too.
* ``kb.create_adr`` (one-shot, queued by an acceptance or a Publish): a new
  ADR page.
* ``kb.adr_draft`` (one-shot, one attempt, queued by Generate): a model
  writes an ADR draft (``adr_drafts``). **Begin** marks the generation
  started and commits, so nothing is open while GitHub or the model answers;
  ``adr_generate.generate`` writes it; **complete** or **fail** store the
  outcome, only if the generation is still open.
* ``kb.adr_housekeeping`` (every 5 min): fails the lost generations
  (``adr_drafts.fail_stale``).

Each handler builds the KB adapter from the settings and hands it to a
function that takes it as an argument, which is what the tests call with a
fake KB. ``now`` can come from the payload
(``beacon-worker run-once kb.poll --now 2026-12-01``).
"""

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, projects
from beacon.auth.principals import Principal
from beacon.config import Settings
from beacon.errors import Conflict
from beacon.kb import (
    adr,
    adr_drafts,
    adr_generate,
    build_kb,
    link,
    panel_url,
    poller,
    render_log,
    writer,
)
from beacon.kb.adr_content import AdrDraftError
from beacon.kb.base import KnowledgeBase
from beacon.models import Project
from beacon.worker.registry import JobContext, handler, periodic, run_now

log = logging.getLogger(__name__)

POLL = "kb.poll"
ADR_HOUSEKEEPING_EVERY_SECONDS = 300
# The audit action of a "Re-read now".
REFRESH = "kb.refresh"


def kb_on(settings: Settings) -> bool:
    return settings.kb_enabled


@periodic(POLL, every=60, timeout=120, when=kb_on)
async def kb_poll(ctx: JobContext) -> None:
    kb = build_kb(ctx.settings)
    if kb is None:
        return
    await poller.poll(ctx.db, kb, now=ctx.now)


async def poll_now(db: AsyncSession, *, now: datetime) -> bool:
    """Queue a poll to run now instead of at its minute (the caller commits).
    Repeated calls while one is waiting or running add nothing, so clicks
    never stack polls: True when this call queued it."""
    return await run_now(db, POLL, now=now)


async def refresh(
    db: AsyncSession,
    kb: KnowledgeBase | None,
    actor: Principal,
    project: Project,
    *,
    now: datetime,
) -> bool:
    """Re-read the KB now for ``project`` (the panel's "Re-read now"). The
    poll reads every linked project, this one with them. Refused with a
    code when the KB link is off, the project has no KB path, or it is
    archived (the poller skips archived projects)."""
    link.require_kb(kb)
    if project.kb_path is None:
        raise Conflict(f"project {project.slug!r} has no KB path", code="kb_no_path")
    projects.require_active(project)
    queued = await poll_now(db, now=now)
    audit.record(db, actor, REFRESH, target=project.project_id, detail=audit.detail(queued=queued))
    return queued


def kb_writes_on(settings: Settings) -> bool:
    return settings.kb_writes_enabled


@periodic("kb.write", every=300, timeout=240, when=kb_writes_on)
async def kb_write(ctx: JobContext) -> None:
    kb = build_kb(ctx.settings)
    if kb is None or not kb.writable:
        return
    # Unlike other handlers this one commits as it goes (once per page): an
    # external page write cannot be rolled back with the database.
    await writer.run(ctx.db, kb, now=ctx.now, zone=render_log.local_zone(), settings=ctx.settings)


@handler(adr_drafts.JOB, timeout=adr_drafts.TIMEOUT_SECONDS, requested=True)
async def kb_adr_draft(ctx: JobContext) -> None:
    db = ctx.db
    draft_id = int(ctx.payload["draft_id"])
    inputs = await adr_drafts.begin(db, draft_id)
    if inputs is None:
        return
    # Committed now: the stale sweep measures from here, and no transaction
    # stays open while GitHub or the model answers.
    await db.commit()
    try:
        generated = await adr_generate.generate(db, inputs, ctx.settings)
    except AdrDraftError as exc:
        await adr_drafts.fail(db, draft_id, str(exc))
        return
    await adr_drafts.complete(db, draft_id, generated)


@periodic("kb.adr_housekeeping", every=ADR_HOUSEKEEPING_EVERY_SECONDS, when=kb_on)
async def kb_adr_housekeeping(ctx: JobContext) -> None:
    """Fail the ADR draft generations the worker lost."""
    failed = await adr_drafts.fail_stale(ctx.db)
    if failed:
        log.info("adr drafts: %d lost generations failed", failed)


@handler(adr.JOB, timeout=120, requested=True)
async def kb_create_adr(ctx: JobContext) -> None:
    await adr.run_request(
        ctx.db,
        build_kb(ctx.settings),
        int(ctx.payload["request_id"]),
        now=ctx.now,
        panel_url=panel_url(ctx.settings),
    )
