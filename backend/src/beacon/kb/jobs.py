"""The KB link's worker jobs.

* ``kb.poll`` (every 60 s): the poller, scheduled only when ``BEACON_KB_URL``
  is set. ``poll_now`` brings the next run forward ("Re-read now").
* ``kb.write`` (every 5 min): the Beacon-owned ``80-Agents/`` pages,
  scheduled only when ``BEACON_KB_WRITE_URL`` is set too.
* ``kb.create_adr`` (one-shot, queued by an acceptance): a new ADR page.

Each handler builds the KB adapter from the settings and hands it to a
function that takes it as an argument, which is what the tests call with a
fake KB. ``now`` can come from the payload
(``beacon-worker run-once kb.poll --now 2026-12-01``).
"""

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.config import Settings, get_settings
from beacon.errors import Conflict
from beacon.kb import adr, build_kb, link, panel_url, poller, render_log, writer
from beacon.kb.base import KnowledgeBase
from beacon.ledger.jobs import payload_now
from beacon.models import Project
from beacon.worker.registry import handler, periodic, run_next_now

POLL = "kb.poll"
# The audit action of a "Re-read now".
REFRESH = "kb.refresh"


def kb_on(settings: Settings) -> bool:
    return settings.kb_enabled


@periodic(POLL, every=60, timeout=120, when=kb_on)
async def kb_poll(db: AsyncSession, payload: dict[str, Any]) -> None:
    kb = build_kb(get_settings())
    if kb is None:
        return
    await poller.poll(db, kb, now=payload_now(payload))


async def poll_now(db: AsyncSession, *, now: datetime) -> bool:
    """Queue the next poll to run now instead of at its minute (the caller
    commits). Repeated calls before that minute add nothing, so clicks never
    stack polls: True when this call queued it."""
    return await run_next_now(db, POLL, now=now)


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
    if project.archived_at is not None:
        raise Conflict(f"project {project.slug!r} is archived", code="project_archived")
    queued = await poll_now(db, now=now)
    audit.record(db, actor, REFRESH, target=project.project_id, detail=audit.detail(queued=queued))
    return queued


def kb_writes_on(settings: Settings) -> bool:
    return settings.kb_writes_enabled


@periodic("kb.write", every=300, timeout=240, when=kb_writes_on)
async def kb_write(db: AsyncSession, payload: dict[str, Any]) -> None:
    settings = get_settings()
    kb = build_kb(settings)
    if kb is None or not kb.writable:
        return
    # Unlike other handlers this one commits as it goes (once per page): an
    # external page write cannot be rolled back with the database.
    await writer.run(
        db, kb, now=payload_now(payload), zone=render_log.local_zone(), settings=settings
    )


@handler(adr.JOB, timeout=120)
async def kb_create_adr(db: AsyncSession, payload: dict[str, Any]) -> None:
    settings = get_settings()
    await adr.run_request(
        db,
        build_kb(settings),
        int(payload["request_id"]),
        now=payload_now(payload),
        panel_url=panel_url(settings),
    )
