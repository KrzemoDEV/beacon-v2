"""Jobs every deployment has: housekeeping and test jobs."""

import asyncio
from datetime import timedelta

from sqlalchemy import delete

from beacon.models import HookOutput, Job
from beacon.realtime.bus import notify
from beacon.worker.registry import JobContext, handler, periodic

DAY = 24 * 3600
# Finished and failed jobs are kept this long for debugging, then removed.
JOB_RETENTION = timedelta(days=7)


@periodic("prune_jobs", every=DAY)
async def prune_jobs(ctx: JobContext) -> None:
    cutoff = ctx.now - JOB_RETENTION
    await ctx.db.execute(delete(Job).where(Job.finished_at < cutoff))
    await ctx.db.execute(delete(Job).where(Job.failed_at < cutoff))


@periodic("prune_hook_outputs", every=DAY)
async def prune_hook_outputs(ctx: JobContext) -> None:
    """Stored hook answers only exist to replay a retried POST, which happens
    within seconds; a week is generous."""
    cutoff = ctx.now - timedelta(days=ctx.settings.hook_outputs_retention_days)
    await ctx.db.execute(delete(HookOutput).where(HookOutput.created_at < cutoff))


@handler("noop")
async def noop(ctx: JobContext) -> None:
    """For checking a deployment: `beacon-worker enqueue noop`."""


@handler("ping")
async def ping(ctx: JobContext) -> None:
    """For checking live updates end to end: `beacon-worker enqueue ping`
    shows up as an `event: ping` frame on every open /api/stream."""
    await notify(ctx.db, "ping", {"sent_at": ctx.now.isoformat()})


@handler("sleep")
async def sleep(ctx: JobContext) -> None:
    """For checking lease expiry: a job that takes ``seconds`` to finish."""
    await asyncio.sleep(float(ctx.payload.get("seconds", 10)))
