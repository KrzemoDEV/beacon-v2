"""The worker's part in reviews. The brief's own job is in ``brief.py``.

* ``review_runs``, every few seconds: gives up on runs that a push, the deadline
  or a day of waiting has overtaken, and on lost briefs; then sends the queued
  runs to machines. Whatever changes a run asks for a round at once
  (``run_rows.dispatch_soon``).
* ``review_auto``, with ``BEACON_REVIEW_AUTO``: starts reviews by itself.
* ``review_run_trace``, queued when a run ends: its trace in Phoenix.
"""

from collections import Counter
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from beacon.ai.client import shared as shared_ai
from beacon.config import Settings
from beacon.domain.reviews import RunStatus, Severity
from beacon.llm.export import Ending, Trace
from beacon.models import Machine, Pull, ReviewFinding, ReviewRun
from beacon.reviews import brief, run_rows, runs
from beacon.worker.registry import JobContext, handler, periodic

EVERY_SECONDS: Final = 15
AUTO_EVERY_SECONDS: Final = 60


@periodic(run_rows.RUNS_JOB, every=EVERY_SECONDS, timeout=60)
async def review_runs(ctx: JobContext) -> None:
    """Runs whether or not GitHub and the agents are on: what was open when
    they went off still ends."""
    await run_rows.fail_moved(ctx.db)
    await run_rows.fail_overdue(ctx.db, ctx.now, ctx.now - runs.MAX_WAIT)
    await brief.fail_lost(ctx.db, ctx.now)
    await ctx.db.commit()
    if ctx.settings.github_enabled:
        await runs.send_queued(ctx.db, ctx.settings, ctx.now)


def _auto(settings: Settings) -> bool:
    return settings.review_auto and settings.github_enabled and settings.agent_enabled


@periodic("review_auto", every=AUTO_EVERY_SECONDS, timeout=60, when=_auto)
async def review_auto(ctx: JobContext) -> None:
    await runs.start_due(ctx.db, ctx.settings, ctx.now)


class _TracePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str


@handler(run_rows.TRACE_JOB)
async def review_run_trace(ctx: JobContext) -> None:
    """What the run was and how it ended: never the prompt, the code or the
    words of a finding, which only the machine's own provider has seen."""
    job = _TracePayload.model_validate(ctx.payload)
    found = (
        await ctx.db.execute(
            select(ReviewRun, Pull, Machine.name)
            .join(Pull, Pull.pull_id == ReviewRun.pull_id)
            .outerjoin(Machine, Machine.machine_id == ReviewRun.machine_id)
            .where(ReviewRun.run_id == job.run_id)
        )
    ).one_or_none()
    if found is None:
        return
    run, pull, machine = found
    severities = await ctx.db.scalars(
        select(ReviewFinding.severity).where(ReviewFinding.run_id == run.run_id)
    )
    found_by = Counter(severities)
    session = f"{pull.repo}#{pull.number}"
    trace = Trace.of(
        f"review-run:{run.run_id}",
        name=f"review {session}",
        session=session,
        metadata={"repo": pull.repo, "pr": pull.number, "run_id": run.run_id},
    )
    ending = Ending(
        started_at=run.created_at,
        ended_at=run.finished_at or ctx.now,
        output=", ".join(f"{found_by[s]} {s.value}" for s in Severity)
        if run.status == RunStatus.DONE.value
        else "",
        error=run.error,
        metadata={
            "commit": run.commit_sha,
            "base": run.base_branch,
            "model": run.model,
            "machine": machine,
            "status": run.status,
            "brief": run.brief,
            "findings": sum(found_by.values()),
            "seconds": run.seconds,
            "cost_usd": run.cost_usd,
            "tool_calls": run.tool_calls,
            "blocked_calls": run.blocked_calls,
            **{f"tokens_{name}": count for name, count in (run.tokens or {}).items()},
        },
    )
    shared_ai(ctx.settings).end_trace(trace, ending)
