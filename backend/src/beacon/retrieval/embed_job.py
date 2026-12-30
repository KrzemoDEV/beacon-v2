"""``embed_backlog``: give the queued chunks their vectors.

Every minute (while an embedding model is configured) the job claims up to
``BATCH`` rows with ``embedding IS NULL`` using ``FOR UPDATE SKIP LOCKED``:
a second worker running the same job skips the locked rows and takes the
next ones, so no row is embedded twice. Documents are embedded **without**
the query prefix (``BEACON_AI_EMBED_QUERY_PREFIX`` is for queries only).

When the embedder fails (down, or a model with the wrong number of
dimensions) the job raises: the worker retries it later with backoff
(``jobs.attempts`` grows) and the rows stay as they were. Search keeps
working meanwhile, full-text only.
"""

import logging
import time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai import client
from beacon.ai.client import AiClient, AiFailed, AiUnavailable
from beacon.ai.endpoints import CALLER_KB_INDEX
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.models import Embedding
from beacon.retrieval.enqueue import embed_on
from beacon.worker.registry import JobContext, periodic

log = logging.getLogger(__name__)

# Small on purpose: a proxy in front of the embedder may cut a request off after
# 30 s, and a CPU embedder needs about that long for 32 full chunks. A batch that
# does not fit fails the same way on every retry.
BATCH = 8
# Batches per run: 256 chunks a minute with a fast embedder. Each one is committed
# on its own.
MAX_BATCHES = 32
# A run starts no further batch after this long, so with a slow embedder it ends
# by itself, as a success, and lets the other background jobs run. The rest of
# TIMEOUT_SECONDS is for the batch it started last.
START_WITHIN_SECONDS = 45.0
TIMEOUT_SECONDS = 120.0


async def embed_batch(db: AsyncSession, ai: AiClient, settings: Settings) -> int:
    """Embed one batch (the caller commits); returns how many rows. Raises
    AiFailed / AiUnavailable with nothing written."""
    rows = (
        await db.scalars(
            select(Embedding)
            .where(Embedding.embedding.is_(None))
            .order_by(Embedding.id)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not rows:
        return 0
    vectors = await ai.embed([row.content for row in rows], query=False, caller=CALLER_KB_INDEX)
    now = utcnow()
    for row, vector in zip(rows, vectors, strict=True):
        row.embedding = vector
        row.embed_model = settings.ai_embed_model
        row.embedded_at = now
    await db.flush()
    return len(rows)


async def drain(
    db: AsyncSession, ai: AiClient, settings: Settings, max_batches: int = MAX_BATCHES
) -> int:
    """Embed up to ``max_batches`` batches, all started within
    ``START_WITHIN_SECONDS``; returns how many rows.

    Commits after each batch, unlike other handlers: a run that fails or is
    cancelled at its time limit keeps what it finished, and no row stays
    locked while later batches are embedded."""
    done = 0
    # time.monotonic(): a clock that never jumps (the wall clock can).
    started = time.monotonic()
    for number in range(max_batches):
        if time.monotonic() - started >= START_WITHIN_SECONDS:
            break
        try:
            count = await embed_batch(db, ai, settings)
        except (AiFailed, AiUnavailable) as exc:
            if number == 0:
                # Nothing done: fail the job, so the worker backs off.
                raise
            # Keep what the earlier batches did; the next run retries.
            log.warning("embedding stopped after %s rows: %s", done, exc)
            break
        await db.commit()
        done += count
        if count < BATCH:
            break
    return done


async def backlog(db: AsyncSession) -> int:
    """How many chunks wait for a vector (shown in /api/ai/status)."""
    count = await db.scalar(
        select(func.count()).select_from(Embedding).where(Embedding.embedding.is_(None))
    )
    return int(count or 0)


@periodic("embed_backlog", every=60, timeout=TIMEOUT_SECONDS, when=embed_on)
async def embed_backlog(ctx: JobContext) -> None:
    await drain(ctx.db, client.shared(ctx.settings), ctx.settings)
