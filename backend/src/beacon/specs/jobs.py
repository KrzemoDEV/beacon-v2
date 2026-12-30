"""The worker side of execution specs: the generation job and housekeeping.

``task_spec_generate`` (queued by ``specs.service``, one attempt, no retry)
runs one generation:

1. **Begin**: the spec, if still ``queued``, becomes ``running`` and that is
   committed at once, so the panel shows it and no transaction stays open
   while the model answers.
2. **Generate**: ``generate()`` gathers the context (``specs.context``),
   fits it to the model's context, asks the model (``specs.prompts``) and
   reads its answer into a ``SpecContent``, or raises
   ``SpecGenerationError``. No transaction is open while GitHub or the
   model answers.
3. **Finish**: the content is stored and, for a task's spec, becomes the
   current one; or the spec fails with the error. Only a spec still
   ``running`` is written: one failed as stale or deleted meanwhile stays
   as it is.

A generation the worker lost stays open until the task's next request or
``task_spec_housekeeping`` (every few minutes) fails it: once the worker
has given up on its job (killed or restarted mid-call, on the last
attempt), or, when it has no open job at all, ``service.STALE_AFTER``
after it started. The same job deletes drafts nobody attached within
``store.DRAFT_TTL``.
"""

import logging
import time
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai.client import shared as shared_ai
from beacon.board.tasks import Acceptance, Brief, Ident, Title
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.github.client import shared as shared_github
from beacon.ingest.redaction import cut
from beacon.specs import context, prompts, service
from beacon.specs.content import (
    MAX_ERROR_CHARS,
    OPEN_STATUSES,
    SpecContent,
    SpecGenerationError,
    SpecStatus,
)
from beacon.specs.context import SpecInputs
from beacon.worker.registry import JobContext, handler, periodic

log = logging.getLogger(__name__)

HOUSEKEEPING_EVERY_SECONDS: Final = 300
# The model gets what is left of the job's time after the context was read,
# but never more than this, and never less than MIN_MODEL_SECONDS (then the
# spec fails rather than ask for an answer that cannot come in time).
# Not Final: tests lower it.
MAX_MODEL_SECONDS = 240.0
MIN_MODEL_SECONDS: Final = 20.0
# Kept free of the job's time to store the answer.
FINISH_SECONDS: Final = 15.0
OUT_OF_TIME: Final = "reading the context left the model no time to answer; generate it again"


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
    is called, and none is while GitHub or the model answers
    (``context.gather`` ends its reads before each network call).

    Raises:
        SpecGenerationError: no spec came of it (the reason is stored).
    """
    # time.monotonic(): a clock that never jumps (the wall clock can).
    deadline = time.monotonic() + service.GENERATE_TIMEOUT_SECONDS - FINISH_SECONDS
    ai = shared_ai(settings)
    gathered = await context.gather(db, inputs, settings, ai=ai, github=shared_github(settings))
    room = prompts.Budget.of(settings, inputs.model)
    fitted = context.fit(gathered, room.material_chars)
    left = deadline - time.monotonic()
    if left < MIN_MODEL_SECONDS:
        raise SpecGenerationError(OUT_OF_TIME)
    log.info("spec %s: asking %s with %d sources", spec_id, inputs.model, len(fitted.sources))
    answer = await prompts.ask(
        ai,
        inputs.model,
        prompts.messages(fitted),
        timeout_seconds=min(MAX_MODEL_SECONDS, left),
        max_tokens=room.answer_tokens,
    )
    return prompts.parse(answer, fitted.sources)


@handler(service.GENERATE_JOB, timeout=service.GENERATE_TIMEOUT_SECONDS, requested=True)
async def task_spec_generate(ctx: JobContext) -> None:
    db = ctx.db
    job = _Payload.model_validate(ctx.payload)
    inputs = await _begin(db, job)
    if inputs is None:
        return
    try:
        content = await generate(db, job.spec_id, inputs=inputs, settings=ctx.settings)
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
async def task_spec_housekeeping(ctx: JobContext) -> None:
    """Fail lost generations; delete drafts nobody attached in time."""
    failed = await service.fail_stale(ctx.db)
    deleted = await service.delete_old_drafts(ctx.db)
    if failed or deleted:
        log.info("specs: %d lost generations failed, %d old drafts deleted", failed, deleted)
