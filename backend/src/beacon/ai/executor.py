"""Proposals: how a write the model asks for becomes (or does not become) a
change (ADR-034, ADR-037).

The model never acts directly. A write tool call becomes a ``proposals`` row,
audited, under the action's policy:

* ``deny``: the row is ``denied`` at once and the model is told why;
* ``confirm``: it waits (``pending``) for the operator's Approve or Reject;
* ``auto``: it runs at once, in the turn, with ``policy`` as the actor.

**A turn that read session text never auto-runs anything** (PLAN-008 open
question 1, the plan's recommendation): if the model's context held fenced
data, an ``auto`` proposal is made ``confirm``. Injected text can at worst
propose something from the closed list, visible on a card before it runs.

Deciding is a *claim*: ``UPDATE proposals SET status = 'approved' WHERE
proposal_id = ... AND status = 'pending' RETURNING ...``. Postgres runs two
such updates of one row one after the other, and the second no longer sees
``pending``, so of two clicks (two tabs, a retry) exactly one executes; the
other gets 409.

Executing calls the action's handler from a registry
(``dict[ActionName, Handler]``) inside a SAVEPOINT, so a refused action
rolls back its own writes but the proposal's ``failed`` row and audit still
commit. A refusal's message is kept verbatim: it is what the operator and
the model need to read.

**Slow work happens before the lock.** An action that needs the network
(``assign_task`` builds its knowledge pack, which asks the embedder) does it
in a *preparer*, run with no transaction open before the proposal's row is
locked; the handler gets the result as ``ctx.prepared`` (audit lesson 12).

**The machine agent's actions finish later.** Their handlers only queue an
action for the machine's agent, so the proposal stays ``approved`` (the
panel shows "approved, running") until the agent answers or the action
expires; ``finish_agent_action`` then ends it and tells the conversation.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from http import HTTPStatus
from types import MappingProxyType
from typing import Any, Final, Literal

from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from beacon import audit
from beacon.ai import actions, fence, loop, schemas, store
from beacon.ai.actions import Payload
from beacon.ai.notices import ActionNotice, NoticeCode, NoticeTarget, is_agent_code
from beacon.ai.policy import effective_policy
from beacon.ai.tools import read
from beacon.auth.principals import ORCHESTRATOR, SYSTEM, Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.actions import ActionName, NoticeOutcome, Policy, ProposalStatus
from beacon.domain.agents import AgentActionState
from beacon.errors import Conflict, DomainError, NotFound, validation_summary
from beacon.ids import new_id
from beacon.models import AgentAction, Proposal
from beacon.realtime.bus import notify
from beacon.registry import Registry

log = logging.getLogger(__name__)

# Actions run under `auto` are done by the policy itself (PLAN-004 §2.3).
POLICY = Principal(kind="policy", id="policy")


class ActionFailed(Exception):
    """The action could not be done; the message is shown verbatim."""


# What the operator and the model are told when a handler fails in a way it did
# not mean to (a database or network error, a bug). The details go to the log,
# not to a card or a prompt.
UNEXPECTED_FAILURE = "the action failed unexpectedly; the server log has the details"
STRANDED_FAILURE = (
    "the action did not finish (the process stopped or lost its connection); "
    "it may or may not have happened, so check before asking again"
)
FIXED_FAILURES = frozenset({UNEXPECTED_FAILURE, STRANDED_FAILURE})


@dataclass
class ActionContext:
    db: AsyncSession
    # The approving human, or POLICY for an `auto` run.
    actor: Principal
    settings: Settings
    proposal: Proposal
    # What the action's preparer returned (None: it has none, or it refused).
    prepared: object = None


@dataclass(frozen=True, slots=True)
class PrepareContext:
    """What a preparer gets: no open session, a factory for short ones."""

    sessions: async_sessionmaker[AsyncSession]
    settings: Settings
    proposal: Proposal


# A handler gets the context and the validated payload and returns a small
# JSON-able result (a TypedDict per action, ai/handlers.py). It raises
# DomainError / ActionFailed to refuse.
Handler = Callable[[ActionContext, Any], Awaitable[Mapping[str, object]]]
HANDLERS: Registry[ActionName, Handler] = Registry("action handler of")
# A preparer does an action's slow part (a network call) before the
# proposal's row is locked; its result reaches the handler as ``prepared``.
Preparer = Callable[[PrepareContext, Any], Awaitable[object]]
PREPARERS: Registry[ActionName, Preparer] = Registry("action preparer of")
# The machine agent's actions: the handler queues them for the machine's
# agent, and the proposal ends when the agent answers (finish_agent_action).
AGENT_ACTIONS = frozenset(
    {ActionName.SEND_TO_SESSION, ActionName.START_SESSION, ActionName.STOP_SESSION}
)
# Actions whose results can carry session text: what the machine agent
# reports. Their result is fenced before the model reads it.
UNTRUSTED_RESULTS = AGENT_ACTIONS


def handles(action: ActionName) -> Callable[[Handler], Handler]:
    """Register the handler of ``action`` (dependency injection through a
    dict: the executor knows the registry, not the Board or the agent)."""

    def decorator(fn: Handler) -> Handler:
        return HANDLERS.add(action, fn)

    return decorator


def prepares(action: ActionName) -> Callable[[Preparer], Preparer]:
    """Register the preparer of ``action`` (see ``prepare``)."""

    def decorator(fn: Preparer) -> Preparer:
        return PREPARERS.add(action, fn)

    return decorator


def ttl(action: ActionName, settings: Settings) -> timedelta:
    # answer_permission is only useful while the request is fresh (v1: a
    # short TTL); everything else waits a day by default (open question 3).
    if action is ActionName.ANSWER_PERMISSION:
        return timedelta(seconds=settings.permission_answer_ttl_seconds)
    return timedelta(seconds=settings.ai_proposal_ttl_seconds)


async def announce(db: AsyncSession, row: Proposal) -> None:
    """The global stream's ``proposal`` kind: ids and status only."""
    await notify(
        db,
        "proposal",
        {
            "proposal_id": row.proposal_id,
            "conversation_id": row.conversation_id,
            "status": row.status,
        },
    )
    await store.announce(db, row.conversation_id)


def _audit_payload(row: Proposal) -> dict[str, Any]:
    return {"action": row.action, "payload": row.payload}


def _audit_detail(row: Proposal, note: str | None = None) -> str | None:
    """The action and its policy, never the payload (the model wrote it)."""
    return audit.detail(
        note, action=row.action, policy=row.policy, read_untrusted=row.read_untrusted or None
    )


@dataclass(frozen=True, slots=True)
class _Failure:
    """How a run ended badly, said once for every reader."""

    # The notice's outcome and stable code: Beacon's own words only.
    outcome: NoticeOutcome
    code: NoticeCode | None
    # For the audit detail: the refusal's code or kind, never its message
    # (it may quote the payload or a session).
    audit_reason: str
    # What the operator and the model are told (kept verbatim).
    message: str


# A failure the handler did not mean (a database or network error, a bug).
_UNEXPECTED = _Failure(NoticeOutcome.FAILED, "unexpected", "unexpected failure", UNEXPECTED_FAILURE)
# What a handler may raise to refuse, as opposed to failing unexpectedly.
_REFUSALS = (DomainError, ActionFailed, ValidationError, ValueError)


def _classify(exc: DomainError | ActionFailed | ValueError) -> _Failure:
    """The failure a handler's refusal stands for: its stable code for the
    notice, its kind for the audit, its message for the operator and the model."""
    if isinstance(exc, DomainError):
        # HTTPStatus(404).phrase is "Not Found".
        kind = exc.code or HTTPStatus(exc.status_code).phrase.lower()
        return _Failure(NoticeOutcome.REFUSED, exc.code, f"refused: {kind}", exc.message)
    if isinstance(exc, ActionFailed):
        return _Failure(NoticeOutcome.FAILED, None, "the action failed", str(exc))
    # A payload that no longer validates (pydantic's ValidationError is a ValueError).
    return _Failure(NoticeOutcome.REFUSED, "invalid_payload", "invalid payload", str(exc))


# The result key naming what an action touched, for the actions whose
# result Beacon itself writes (never a machine agent's report): a key of the
# handler's result type (ai/handlers.py), guarded by test_handlers' notice test.
_TARGETS: dict[ActionName, tuple[str, Literal["task", "session", "machine"]]] = {
    ActionName.CREATE_TASK: ("task_id", "task"),
    ActionName.ASSIGN_TASK: ("task_id", "task"),
    ActionName.ACK_SESSION: ("session_id", "session"),
}


def _target(row: Proposal, outcome: NoticeOutcome) -> NoticeTarget | None:
    """What the action touched, from Beacon's own result: the task or session
    an action ran on, or the machine an agent action was queued for. Never
    from the payload (the model wrote it) or an agent's report."""
    action = ActionName(row.action)
    if outcome is NoticeOutcome.SENT:
        key, kind = "machine", "machine"
    elif outcome is NoticeOutcome.EXECUTED and action in _TARGETS:
        key, kind = _TARGETS[action]
    else:
        return None
    value = (row.result or {}).get(key)
    return NoticeTarget(kind=kind, id=value) if isinstance(value, str) else None


def _notice(
    row: Proposal, outcome: NoticeOutcome, error_code: NoticeCode | None = None
) -> ActionNotice:
    """The ``notice`` of an action_result message about ``row``."""
    return ActionNotice(
        action=ActionName(row.action),
        outcome=outcome,
        proposal_id=row.proposal_id,
        target=_target(row, outcome),
        error_code=error_code,
    )


async def propose(
    db: AsyncSession,
    *,
    conversation_id: str,
    message_id: str | None,
    tool_call_id: str | None,
    payload: Payload,
    read_untrusted: bool,
    settings: Settings,
) -> Proposal:
    """Store a proposal under its policy (the caller commits)."""
    action = ActionName(payload.model_dump()["action"])
    policy = await effective_policy(db, action)
    if read_untrusted and policy is Policy.AUTO:
        policy = Policy.CONFIRM
    now = utcnow()
    data = actions.stored(payload)
    row = Proposal(
        proposal_id=new_id(),
        conversation_id=conversation_id,
        message_id=message_id,
        tool_call_id=tool_call_id,
        action=action.value,
        payload=data,
        payload_digest=audit.digest(data) or "",
        policy=policy.value,
        status=ProposalStatus.PENDING.value,
        read_untrusted=read_untrusted,
        expires_at=now + ttl(action, settings),
        created_at=now,
    )
    if policy is Policy.DENY:
        row.status = ProposalStatus.DENIED.value
        row.decided_by_kind = POLICY.kind
        row.decided_at = now
    db.add(row)
    await db.flush()
    audit.record(
        db,
        ORCHESTRATOR,
        "proposal.created",
        target=row.proposal_id,
        payload=data,
        detail=_audit_detail(row),
    )
    if policy is Policy.DENY:
        audit.record(
            db,
            POLICY,
            "proposal.denied",
            target=row.proposal_id,
            payload=_audit_payload(row),
            outcome="denied",
            detail=_audit_detail(row),
        )
    await announce(db, row)
    return row


async def claim(
    db: AsyncSession, proposal_id: str, to: ProposalStatus, actor: Principal
) -> Proposal:
    """Move a pending proposal to ``to`` (approved or rejected), or raise:
    NotFound, or Conflict when it is no longer pending (someone else
    decided, it ran, it expired). The caller commits."""
    now = utcnow()
    claimed = await db.scalar(
        update(Proposal)
        .where(
            Proposal.proposal_id == proposal_id,
            Proposal.status == ProposalStatus.PENDING.value,
            Proposal.expires_at > now,
        )
        .values(status=to.value, decided_by_kind=actor.kind, decided_at=now)
        .returning(Proposal)
        .execution_options(populate_existing=True)
    )
    if claimed is not None:
        verb = "approved" if to is ProposalStatus.APPROVED else "rejected"
        audit.record(
            db,
            actor,
            f"proposal.{verb}",
            target=proposal_id,
            payload=_audit_payload(claimed),
            detail=_audit_detail(claimed),
        )
        await announce(db, claimed)
        return claimed
    row = await db.get(Proposal, proposal_id, populate_existing=True)
    if row is None:
        raise NotFound(f"no proposal {proposal_id!r}")
    if row.status == ProposalStatus.PENDING.value:
        # Past its time, not swept yet (the worker's proposal_expiry job).
        raise Conflict("this proposal has expired", code="proposal_expired")
    # Once swept the status itself says "expired": the same refusal for the panel.
    expired = row.status == ProposalStatus.EXPIRED.value
    raise Conflict(
        f"this proposal is {row.status}, not pending",
        code="proposal_expired" if expired else "proposal_not_pending",
    )


async def expire(db: AsyncSession, row: Proposal) -> None:
    row.status = ProposalStatus.EXPIRED.value
    row.decided_at = utcnow()
    row.decided_by_kind = SYSTEM.kind
    await db.flush()
    audit.record(
        db,
        SYSTEM,
        "proposal.expired",
        target=row.proposal_id,
        payload=_audit_payload(row),
        detail=_audit_detail(row),
    )
    await announce(db, row)


async def prepare(
    sessions: async_sessionmaker[AsyncSession], row: Proposal, settings: Settings
) -> object:
    """Run the preparer of ``row``'s action, if it has one, for ``execute``'s
    ``prepared``. The caller holds no transaction: the preparer may wait on
    the network.

    None when there is nothing to prepare or the preparer failed: what it
    builds is optional (a knowledge pack never fails an assignment), and the
    handler checks everything again under the lock and says what is wrong.
    """
    action = ActionName(row.action)
    preparer = PREPARERS.get(action)
    if preparer is None:
        return None
    ctx = PrepareContext(sessions=sessions, settings=settings, proposal=row)
    try:
        return await preparer(ctx, actions.parse(action, row.payload))
    except _REFUSALS:
        return None
    except Exception:
        # Not a reason to leave the proposal approved and unrun: the handler
        # runs without it, and reports its own failure if there is one.
        log.exception("preparing %s of proposal %s failed", action, row.proposal_id)
        return None


async def execute(
    db: AsyncSession,
    row: Proposal,
    actor: Principal,
    settings: Settings,
    *,
    prepared: object = None,
) -> Proposal:
    """Run an approved proposal through its handler (the caller commits).
    ``prepared`` is what ``prepare`` returned for it, before the transaction.

    Re-validates the stored payload: the world may have changed since it was
    proposed, and the services the handlers call check it again too.
    """
    row, _ = await _execute(db, row, actor, settings, prepared)
    return row


async def _execute(
    db: AsyncSession, row: Proposal, actor: Principal, settings: Settings, prepared: object
) -> tuple[Proposal, _Failure | None]:
    """``execute``, and how it failed (None: it ran, or was queued)."""
    # Lock the row and look again: the sweep may have given up on this proposal
    # while this process was getting to it, and a late finisher must not undo
    # that (or run the action a second time). Holding the lock until the commit
    # also keeps the sweep (skip_locked) away while the handler runs.
    await db.refresh(row, with_for_update=True)
    if row.status != ProposalStatus.APPROVED.value:
        log.warning("proposal %s is %s, not approved: not executing", row.proposal_id, row.status)
        return row, None
    action = ActionName(row.action)
    handler = HANDLERS.get(action)
    failure: _Failure | None = None
    result: Mapping[str, object] = {}
    try:
        payload = actions.parse(action, row.payload)
        if handler is None:
            raise ActionFailed(f"Beacon has no executor for {action.value} yet")
        ctx = ActionContext(db=db, actor=actor, settings=settings, proposal=row, prepared=prepared)
        # A SAVEPOINT: a refusal rolls back the handler's writes only.
        async with db.begin_nested():
            result = await handler(ctx, payload)
    except _REFUSALS as exc:
        failure = _classify(exc)
    except Exception:
        # The claim already committed "approved". The worker's sweep would end
        # it as failed after ten minutes, but only with "it may or may not have
        # happened": whatever went wrong here, say so now and precisely.
        # (CancelledError is not an Exception, so a shutdown still propagates.)
        # The savepoint above already undid the handler's writes.
        log.exception("action %s of proposal %s failed unexpectedly", action, row.proposal_id)
        failure = _UNEXPECTED
    if failure is not None:
        await _mark_failed(db, row, actor, failure.message, failure.audit_reason)
    elif action in AGENT_ACTIONS:
        # Queued for the machine's agent: it stays approved (running) until
        # the agent answers. The result names the queued action meanwhile.
        row.result = dict(result)
        await db.flush()
    else:
        row.status = ProposalStatus.EXECUTED.value
        row.result = dict(result)
        row.executed_at = utcnow()
        await db.flush()
        audit.record(
            db,
            actor,
            "proposal.executed",
            target=row.proposal_id,
            payload=_audit_payload(row),
            detail=_audit_detail(row),
        )
    await announce(db, row)
    return row, failure


async def _mark_failed(
    db: AsyncSession, row: Proposal, actor: Principal, error: str, reason: str
) -> None:
    """The one way a proposal ends as failed: status, message, audit row.

    ``error`` is what the operator and the model are told (it may quote a
    session); ``reason`` says the same in Beacon's own words, for the audit
    detail."""
    row.status = ProposalStatus.FAILED.value
    row.error = error[:2000]
    row.executed_at = utcnow()
    await db.flush()
    audit.record(
        db,
        actor,
        "proposal.failed",
        target=row.proposal_id,
        payload=_audit_payload(row),
        outcome="error",
        detail=_audit_detail(row, reason),
    )


async def fail_stranded(db: AsyncSession, row: Proposal) -> None:
    """End a proposal that was approved but never got a result (the caller commits).

    Never re-run: the action may already have happened (a message sent to a
    session), so the operator and the model are told to check first.
    """
    await _mark_failed(db, row, SYSTEM, STRANDED_FAILURE, "did not finish")
    await announce(db, row)
    await store.append_message(
        db,
        row.conversation_id,
        "action_result",
        f"[Beacon] Proposal {row.proposal_id} ({row.action}) was approved but did not finish. "
        + outcome_text(row),
        untrusted=is_untrusted(row),
        notice=_notice(row, NoticeOutcome.FAILED, "did_not_finish"),
    )


async def finish_agent_action(db: AsyncSession, action: AgentAction, actor: Principal) -> None:
    """End the proposal that queued ``action``, now that the action is final
    (the caller holds the action's row and commits).

    ``actor`` is whoever ended the action: the machine, for its agent's
    answer, or the system, for an expiry. The outcome goes to the
    conversation as a notice. The agent's words (a result, a refusal) are
    marked untrusted; an expiry's reason is Beacon's own, so it does not stop
    later ``auto`` actions of the conversation.
    """
    if action.proposal_id is None:  # sent by hand (beacon-agent-dispatch)
        return
    row = await db.get_one(
        Proposal, action.proposal_id, with_for_update=True, populate_existing=True
    )
    if row.status != ProposalStatus.APPROVED.value:
        log.warning("proposal %s is %s, not approved: not finishing", row.proposal_id, row.status)
        return
    state = AgentActionState(action.state)
    if state is AgentActionState.SUCCEEDED:
        outcome = NoticeOutcome.EXECUTED
        row.status = ProposalStatus.EXECUTED.value
        row.result = action.result
        row.executed_at = utcnow()
        await db.flush()
        audit.record(
            db,
            actor,
            "proposal.executed",
            target=row.proposal_id,
            payload=_audit_payload(row),
            detail=_audit_detail(row),
        )
    else:
        row.result = None
        if state is AgentActionState.EXPIRED:
            outcome = NoticeOutcome.EXPIRED
            error = f"the machine's agent did not run it: {action.error_message}"
            reason = "the agent did not run it"
        else:
            rejected = state is AgentActionState.REJECTED
            outcome = NoticeOutcome.REFUSED if rejected else NoticeOutcome.FAILED
            verb = "refused" if rejected else "failed"
            error = f"the machine's agent {verb} it ({action.error_code}): {action.error_message}"
            # The code is a closed list (agents/protocol.py); the message is the agent's.
            reason = f"the agent {verb} it ({action.error_code})"
        await _mark_failed(db, row, actor, error, reason)
    await announce(db, row)
    # The code is the agent's (a closed list; an expiry's is "expired").
    code = action.error_code if is_agent_code(action.error_code) else None
    await store.append_message(
        db,
        row.conversation_id,
        "action_result",
        f"[Beacon] The machine's agent finished proposal {row.proposal_id} ({row.action}). "
        + outcome_text(row),
        untrusted=state is not AgentActionState.EXPIRED,
        notice=_notice(row, outcome, code),
    )


def _agent_result(row: Proposal) -> bool:
    """Whether ``row.result`` is what a machine agent reported (session text),
    rather than Beacon's own note of the action it queued."""
    return (
        ActionName(row.action) in UNTRUSTED_RESULTS
        and row.status == ProposalStatus.EXECUTED.value
        and row.result is not None
    )


def is_untrusted(row: Proposal) -> bool:
    """Whether the outcome message carries text the model must treat as data:
    a result that can hold session text, or a failure message that may quote
    it (a refusal repeats whatever the service was looking at). Beacon's own
    fixed failure sentences quote nothing, and flagging them would stop every
    later ``auto`` action in the conversation after one transient error."""
    quotes_data = row.error is not None and row.error not in FIXED_FAILURES
    return quotes_data or _agent_result(row)


def outcome_text(row: Proposal) -> str:
    """What the model is told about a proposal, as compact JSON. A result
    that can carry session text is fenced."""
    data: dict[str, Any] = {"proposal_id": row.proposal_id, "action": row.action}
    if row.status == ProposalStatus.PENDING.value:
        data["status"] = "pending_confirmation"
        data["note"] = "Waiting for the operator's Approve/Reject; it has not run."
    elif row.status == ProposalStatus.DENIED.value:
        data["status"] = "denied"
        data["reason"] = "policy"
        data["note"] = "The operator's policy forbids this action. Do not retry or work around it."
    else:
        data["status"] = row.status
        if row.status == ProposalStatus.APPROVED.value:
            data["note"] = "Sent to the machine's agent; its outcome follows in a later notice."
        if row.error:
            data["error"] = fence.fence(row.error, "action-error")
        if row.result is not None:
            if _agent_result(row):
                data["result"] = fence.fence(row.result, "action-result")
            else:
                data["result"] = row.result
    return fence.to_json(data)


async def decide(
    session_factory: async_sessionmaker[AsyncSession],
    proposal_id: str,
    *,
    approve: bool,
    actor: Principal,
    settings: Settings,
) -> Proposal:
    """The operator's Approve or Reject, then the outcome as a notice in the
    conversation (``action_result``). Two transactions: the claim commits
    first, so a slow or failing action can never leave a proposal pending."""
    to = ProposalStatus.APPROVED if approve else ProposalStatus.REJECTED
    async with session_factory() as db:
        row = await claim(db, proposal_id, to, actor)
        await db.commit()
    # Between the two transactions: the slow part holds no lock.
    prepared = await prepare(session_factory, row, settings) if approve else None
    async with session_factory() as db:
        row = await db.get_one(Proposal, proposal_id, populate_existing=True)
        if approve:
            row, failed = await _execute(db, row, actor, settings, prepared)
            outcome = failed.outcome if failed else _settled(row)
            sentence = (
                f"[Beacon] The operator approved proposal {row.proposal_id} ({row.action}); "
                f"it {_APPROVED_ENDINGS.get(outcome, 'failed')}. "
            )
            fields = _notice(row, outcome, failed.code if failed else None)
        else:
            sentence = (
                f"[Beacon] The operator rejected proposal {row.proposal_id} ({row.action}); "
                "do not retry it unless the operator asks. "
            )
            fields = _notice(row, NoticeOutcome.REJECTED)
        await store.append_message(
            db,
            row.conversation_id,
            "action_result",
            sentence + outcome_text(row),
            untrusted=is_untrusted(row),
            notice=fields,
        )
        await db.commit()
    return row


def _settled(row: Proposal) -> NoticeOutcome:
    """The outcome of an approved proposal that did not fail in this run: it
    ran, was queued for a machine's agent, or something else (the sweep)
    had already ended it as failed."""
    if row.status == ProposalStatus.EXECUTED.value:
        return NoticeOutcome.EXECUTED
    if row.status == ProposalStatus.APPROVED.value:
        return NoticeOutcome.SENT
    return NoticeOutcome.FAILED


# How an approved proposal ended, in the sentence the conversation gets.
_APPROVED_ENDINGS: Final = MappingProxyType(
    {
        NoticeOutcome.EXECUTED: "was executed",
        NoticeOutcome.SENT: "was sent to the machine's agent",
    }
)


# --- the loop's side: write tools ------------------------------------------------------


def action_schemas(settings: Settings) -> list[dict[str, Any]]:
    return [actions.tool_schema(action) for action in ActionName]


async def dispatch_action(
    state: loop.TurnState, call_id: str, name: str, arguments: str
) -> loop.ActionResult | None:
    """A write tool call from the model: validate, propose, maybe run."""
    try:
        action = ActionName(name)
    except ValueError:
        return None
    if state.proposals >= loop.MAX_PROPOSALS:
        return read.refused(
            f"at most {loop.MAX_PROPOSALS} proposals per turn; let the operator decide first"
        ), []
    try:
        payload = actions.parse(action, arguments)
    except (ValidationError, ValueError) as exc:
        detail = (
            validation_summary(exc, "arguments") if isinstance(exc, ValidationError) else str(exc)
        )
        return read.refused(f"invalid arguments for {name}: {detail}"), []
    state.proposals += 1
    async with state.session_factory() as db:
        row = await propose(
            db,
            conversation_id=state.conversation_id,
            message_id=state.message_id,
            tool_call_id=call_id,
            payload=payload,
            read_untrusted=state.read_untrusted,
            settings=state.settings,
        )
        await db.commit()
    if row.policy == Policy.AUTO.value:
        # Before the claim, whose row lock lasts until the commit.
        prepared = await prepare(state.session_factory, row, state.settings)
        async with state.session_factory() as db:
            await loop.require_held(db, state)
            row = await claim(db, row.proposal_id, ProposalStatus.APPROVED, POLICY)
            row = await execute(db, row, POLICY, state.settings, prepared=prepared)
            await db.commit()
    output = read.ToolOutput(
        content=outcome_text(row),
        ok=row.status not in (ProposalStatus.FAILED.value, ProposalStatus.DENIED.value),
        untrusted=is_untrusted(row),
        preview=f"{row.action}: {row.status}",
    )
    async with state.session_factory() as db:
        card = (await schemas.card(db, row)).model_dump(mode="json")
    return output, [loop.TurnEvent("proposal", card)]


# Plug the write tools into the loop. Done at import; beacon/plugins.py
# imports this module in every process.
loop.action_dispatch = dispatch_action
loop.action_schemas = action_schemas
