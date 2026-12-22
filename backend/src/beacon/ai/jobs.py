"""The AI chat's worker jobs."""

from datetime import timedelta

from sqlalchemy import exists, select

from beacon.ai import executor, turns
from beacon.config import Settings
from beacon.domain.actions import ProposalStatus
from beacon.domain.agents import OPEN_STATES
from beacon.models import AgentAction, Proposal
from beacon.worker.registry import JobContext, periodic


def ai_on(settings: Settings) -> bool:
    return settings.ai_enabled


# An approved proposal normally gets its result within seconds (a job attempt
# is cut off after 300 s at most). Past this, the process that claimed it is gone.
# One whose machine-agent action is still open is not stranded: that action
# ends it, when the agent answers or the action expires.
STRANDED_AFTER = timedelta(minutes=10)
_AGENT_STILL_ON_IT = exists().where(
    AgentAction.proposal_id == Proposal.proposal_id,
    AgentAction.state.in_([state.value for state in OPEN_STATES]),
)


@periodic("chat_turn_sweep", every=30, timeout=60)
async def chat_turn_sweep(ctx: JobContext) -> None:
    """Turns whose worker died become ``interrupted`` and are never run again.
    Runs with AI off too, when nothing takes the queued ones: they end."""
    await turns.end_lost(ctx.db)
    if not ctx.settings.ai_enabled:
        await turns.end_unrunnable(ctx.db)


@periodic("chat_turn_events_prune", every=3600, timeout=120)
async def chat_turn_events_prune(ctx: JobContext) -> None:
    """The events of turns that ended over a day ago; their messages stay."""
    await turns.prune_events(ctx.db, ctx.now)


@periodic("proposal_expiry", every=60, timeout=60)
async def proposal_expiry(ctx: JobContext) -> None:
    """Pending proposals past their time become ``expired`` (audited), so an
    old card cannot be approved after the world moved on. Runs whether or
    not AI is configured now: proposals made before it was switched off
    still expire. Approved proposals that never got a result (the process
    died after the claim) are ended as ``failed``, and never re-run."""
    db, now = ctx.db, ctx.now
    stranded = await db.scalars(
        select(Proposal)
        .where(
            Proposal.status == ProposalStatus.APPROVED.value,
            Proposal.decided_at < now - STRANDED_AFTER,
            ~_AGENT_STILL_ON_IT,
        )
        .with_for_update(skip_locked=True)
        .limit(500)
    )
    for row in stranded.all():
        await executor.fail_stranded(db, row)
    rows = await db.scalars(
        select(Proposal)
        .where(
            Proposal.status == ProposalStatus.PENDING.value,
            Proposal.expires_at < now,
        )
        .with_for_update(skip_locked=True)
        .limit(500)
    )
    for row in rows.all():
        await executor.expire(db, row)
