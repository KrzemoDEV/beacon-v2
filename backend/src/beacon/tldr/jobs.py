"""The worker side of the summaries: the generation and housekeeping.

A generation has one attempt. It marks the row ``running`` and commits, so the
panel shows it and no transaction is open while the model answers; then it asks
the model and stores what came of it (``service.finish``).
"""

import logging
from typing import Final

from pydantic import BaseModel, ConfigDict

from beacon.ai.client import shared as shared_ai
from beacon.board.tasks import Ident
from beacon.tldr import prompts, service
from beacon.tldr.content import TldrError
from beacon.worker.registry import JobContext, handler, periodic

log = logging.getLogger(__name__)

# The model's time (``prompts.MODEL_TIMEOUT_SECONDS``) and room to store the answer.
JOB_TIMEOUT_SECONDS: Final = 150.0
HOUSEKEEPING_EVERY_SECONDS: Final = 300
# It reads the text of every summary, so not as often.
FORGET_EVERY_SECONDS: Final = 3_600


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tldr_id: Ident


@handler(service.JOB, timeout=JOB_TIMEOUT_SECONDS, requested=True)
async def tldr_generate(ctx: JobContext) -> None:
    db = ctx.db
    job = _Payload.model_validate(ctx.payload)
    begun = await service.begin(db, job.tldr_id)
    if begun is None:
        return
    model, source = begun
    await db.commit()
    content, error = None, None
    try:
        content = await prompts.write(shared_ai(ctx.settings), ctx.settings, model, source)
    except TldrError as exc:
        error = str(exc)
        log.warning("no summary %s: %s", job.tldr_id, error)
    await service.finish(db, job.tldr_id, source.sha, content=content, error=error)


@periodic("tldr_housekeeping", every=HOUSEKEEPING_EVERY_SECONDS)
async def tldr_housekeeping(ctx: JobContext) -> None:
    """Fail lost generations; delete old summaries."""
    failed = await service.fail_lost(ctx.db)
    deleted = await service.delete_old(ctx.db)
    if failed or deleted:
        log.info("summaries: %d lost ones failed, %d old ones deleted", failed, deleted)


@periodic("tldr_forget_gone", every=FORGET_EVERY_SECONDS)
async def tldr_forget_gone(ctx: JobContext) -> None:
    """Delete the summaries of texts that were deleted, retracted or quarantined."""
    if gone := await service.delete_gone(ctx.db):
        log.info("summaries: %d deleted with their text", gone)
