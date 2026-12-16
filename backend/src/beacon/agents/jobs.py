"""The machine agent's worker job."""

from beacon.agents.dispatch import expire_due
from beacon.worker.registry import JobContext, periodic


@periodic("agent_action_expiry", every=15, timeout=30)
async def agent_action_expiry(ctx: JobContext) -> None:
    """Actions nobody delivered in time become ``expired`` (audited) and are
    never sent. Runs whether or not agents are on now, so actions queued
    before the switch went off still end."""
    await expire_due(ctx.db, ctx.now)
