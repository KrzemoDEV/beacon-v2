"""The worker side of execution specs: the generation job and housekeeping.

``task_spec_generate`` (queued by ``specs.service``, one attempt, no retry)
runs one generation:

1. **Begin**: the spec, if still ``queued``, becomes ``running`` and that is
   committed at once, so the panel shows it and no transaction stays open
   while the model answers (as in ``reviews.jobs``).
2. **Generate**: ``generate()`` turns the inputs into a ``SpecContent``, or
   raises ``SpecGenerationError``. It is the one seam the generation itself
   plugs into; until then it fails every spec with ``NOT_IMPLEMENTED``.
3. **Finish**: the content is stored and, for a task's spec, becomes the
   current one; or the spec fails with the error. Only a spec still
   ``running`` is written: one failed as stale or deleted meanwhile stays
   as it is.

A generation the worker lost (killed, timed out) stays open until
``service.STALE_AFTER`` has passed since it started; then the task's next
request or the hourly ``task_spec_housekeeping`` fails it. The same job
deletes drafts nobody attached within ``store.DRAFT_TTL``.
"""

import logging
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.board.service import Acceptance, Brief, Ident, Title
from beacon.clock import utcnow
from beacon.config import Settings, get_settings
from beacon.ingest.redaction import cut
from beacon.specs import service
from beacon.specs.content import MAX_ERROR_CHARS, OPEN_STATUSES, SpecContent, SpecStatus
from beacon.worker.registry import handler, periodic

log = logging.getLogger(__name__)

NOT_IMPLEMENTED: Final = "generation is not implemented yet"
HOUSEKEEPING_EVERY_SECONDS: Final = 3600


class SpecGenerationError(Exception):
    """A generation that produced no spec. The message becomes the spec's
    ``error``, shown in the panel: it must not hold secrets or session text."""


@dataclass(frozen=True, slots=True)
class SpecInputs:
    """What a generation is asked to plan: the text the request named (the
    task's, or the New task dialog's for a draft) and where it belongs."""

    spec_id: str
    # None for a draft.
    task_id: str | None
    project_id: str | None
    model: str
    title: str
    brief: str
    acceptance: str | None


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec_id: Ident
    title: Title
    brief: Brief
    acceptance: Acceptance | None = None


async def generate(
    db: AsyncSession, spec_id: str, *, inputs: SpecInputs, settings: Settings
) -> SpecContent:
    """Write the spec ``spec_id`` asks for. No transaction is open when this
    is called; one opened to read context must end before the model call.

    Raises:
        SpecGenerationError: no spec came of it (the reason is stored).
    """
    raise SpecGenerationError(NOT_IMPLEMENTED)


@handler(service.GENERATE_JOB, timeout=service.GENERATE_TIMEOUT_SECONDS)
async def task_spec_generate(db: AsyncSession, payload: dict[str, Any]) -> None:
    job = _Payload.model_validate(payload)
    inputs = await _begin(db, job)
    if inputs is None:
        return
    try:
        content = await generate(db, job.spec_id, inputs=inputs, settings=get_settings())
    except SpecGenerationError as exc:
        await _fail(db, job.spec_id, str(exc))
        return
    await _complete(db, job.spec_id, content)


async def _begin(db: AsyncSession, job: _Payload) -> SpecInputs | None:
    """Mark the spec ``running`` and commit; None when it is not queued
    (deleted, failed as stale, or run already)."""
    spec, task = await service.lock_spec(db, job.spec_id)
    if spec is None or spec.status != SpecStatus.QUEUED:
        return None
    spec.status = SpecStatus.RUNNING.value
    # The stale sweep measures from here.
    spec.started_at = utcnow()
    await service.announce(db, spec, task)
    inputs = SpecInputs(
        spec_id=spec.spec_id,
        task_id=spec.task_id,
        project_id=spec.project_id,
        model=spec.model,
        title=job.title,
        brief=job.brief,
        acceptance=job.acceptance,
    )
    # Committed now (the one place a job commits before it ends): the panel
    # shows "generating", and nothing stays open while the model answers.
    await db.commit()
    return inputs


async def _complete(db: AsyncSession, spec_id: str, content: SpecContent) -> None:
    """Store the content; a task's spec becomes its current one."""
    spec, task = await service.lock_spec(db, spec_id)
    if spec is None or spec.status != SpecStatus.RUNNING:
        return
    service.fill(spec, content)
    spec.sources = [source.model_dump() for source in content.sources]
    spec.status = SpecStatus.DONE.value
    spec.finished_at = utcnow()
    if task is not None:
        await service.demote_current(db, task.task_id)
        spec.is_current = True
    await service.announce(db, spec, task)


async def _fail(db: AsyncSession, spec_id: str, error: str) -> None:
    spec, task = await service.lock_spec(db, spec_id)
    if spec is None or spec.status not in OPEN_STATUSES:
        return
    spec.status = SpecStatus.FAILED.value
    spec.error = cut(error, MAX_ERROR_CHARS)
    spec.finished_at = utcnow()
    await service.announce(db, spec, task)


@periodic("task_spec_housekeeping", every=HOUSEKEEPING_EVERY_SECONDS)
async def task_spec_housekeeping(db: AsyncSession, payload: dict[str, Any]) -> None:
    """Fail lost generations; delete drafts nobody attached in time."""
    failed = await service.fail_stale(db)
    deleted = await service.delete_old_drafts(db)
    if failed or deleted:
        log.info("specs: %d lost generations failed, %d old drafts deleted", failed, deleted)
