"""The outbox: what the Board may say to a running session, delivered at most once.
How a directive's text is written and fenced is in ``directive_render``.

Ported from v1's ``backend/directives.py``. A directive reaches a coding
agent's *context*, so the rules live in this one file:

* **A closed vocabulary with no commands.** ``DirectiveKind`` (in
  ``beacon.domain.directives``) is the whole of it, and
  each payload is rebuilt by ``validate``, so nothing but the kind's own
  fields can ride along. There is no ``run_command`` kind, behind any flag:
  the worst a compromised Beacon can do here is put *text* in front of an
  agent that still has its own permission prompts.
* **Text framed as Beacon's data.** ``render`` labels a brief as written on
  the Beacon board (an execution spec as a model's plan to consider, and an
  operator's reply as that person's message, no more) and fences it with a
  delimiter that contains the directive's random id, so text inside the brief
  cannot close the fence. What Beacon says in
  its own words outside the fence carries only names from a closed alphabet:
  the task's branch (``_branch``) is re-checked here before it is stored.
* **Exactly once per carrying event.** The claim is a conditional UPDATE
  that records which event carried it (``delivered_event_id``, unique). It
  runs inside the event's own transaction, so the claim and the stored hook
  answer commit together, and a retried POST replays the stored answer
  instead of claiming again.
* **Off means nothing is queued.** With ``BEACON_DIRECTIVES_ENABLED`` off,
  ``queue`` stores nothing, so turning the switch on later does not release
  a backlog of briefs queued while the operator believed none could be sent.
"""

import secrets
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import Principal
from beacon.config import Settings
from beacon.domain.directives import DirectiveKind
from beacon.domain.remotes import normalize_remote
from beacon.domain.reviews import valid_branch
from beacon.domain.status import announces_reply
from beacon.errors import Invalid
from beacon.models import Directive

# The hooks on which each kind can be acted on. A brief and an operator's reply
# on all three: on Stop either is the session's next turn (additionalContext
# keeps the session going), on UserPromptSubmit it rides with the prompt, which
# is the only hook an idle session has left. A withdrawal only on
# UserPromptSubmit, never on Stop, which would restart an idle session only to
# tell it to stop.
DELIVERY_HOOKS: dict[DirectiveKind, frozenset[str]] = {
    DirectiveKind.ASSIGN_TASK: frozenset({"SessionStart", "Stop", "UserPromptSubmit"}),
    DirectiveKind.WITHDRAW_TASK: frozenset({"UserPromptSubmit"}),
    DirectiveKind.OPERATOR_MESSAGE: frozenset({"SessionStart", "Stop", "UserPromptSubmit"}),
}
ALL_DELIVERY_HOOKS: frozenset[str] = frozenset().union(*DELIVERY_HOOKS.values())

# Why a delivered brief was withdrawn, in words for the session.
WITHDRAW_REASONS = {
    "released": "the operator took it back",
    "cancelled": "the task was cancelled",
    "failed": "the task was marked failed",
    "done": "the task was marked done",
    "review": "the task was moved to review",
    "lease_expired": "this session stopped reporting to Beacon for too long",
    "undelivered": "the brief could not be delivered in time",
    "deleted": "the task was deleted",
}


class DirectiveRejected(Invalid):
    """The payload does not match its kind: a bug in the caller, refused
    rather than stored."""


def _text(payload: dict[str, Any], key: str, *, required: bool = True) -> str | None:
    value = payload.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise DirectiveRejected(f"directive field {key!r} must be non-empty text")
    return value


# The fields of a brief that name its repository and branches.
BRANCH_KEYS = ("repo", "base_branch", "work_branch")


def checked_branch(branch: Any) -> dict[str, str] | None:
    """The task's branch (``board/branches.py``) with its three names and
    nothing else, or None for a task without a repository.

    ``directive_render`` prints these names outside the fence, inside git
    commands the session is told to run. So each is checked again here, whoever
    the caller is: the repository must be a normalised remote (lowercase host
    and path, no credentials) and both branches must pass ``valid_branch``.
    """
    if branch is None:
        return None
    if not isinstance(branch, dict):
        raise DirectiveRejected("directive field 'branch' must be an object")
    names: dict[str, str] = {}
    for key in BRANCH_KEYS:
        name = branch.get(key)
        if not isinstance(name, str):
            raise DirectiveRejected(f"directive field 'branch' needs {key!r} as text")
        names[key] = name
    if normalize_remote(names["repo"]) != names["repo"]:
        raise DirectiveRejected("directive field 'branch' needs a normalised repository")
    if not (valid_branch(names["base_branch"]) and valid_branch(names["work_branch"])):
        raise DirectiveRejected("directive field 'branch' needs two valid branch names")
    return names


# How an assignment's execution spec went out (``spec_delivery``): whole in the
# brief, or as a one-line pointer to the ``task_spec`` tool. None: no spec.
SpecSent = Literal["whole", "pointer"]


def _spec_sent(payload: dict[str, Any], spec: str | None) -> SpecSent | None:
    """``spec_sent``, which must say how ``spec`` went out, and be None
    exactly when there is no spec."""
    sent = payload.get("spec_sent")
    if spec is None and sent is None:
        return None
    if spec is not None and sent == "whole":
        return "whole"
    if spec is not None and sent == "pointer":
        return "pointer"
    raise DirectiveRejected("directive field 'spec_sent' must say how its spec is sent")


def validate(kind: DirectiveKind, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload with only the fields ``kind`` defines, or ``DirectiveRejected``.

    Returning a rebuilt dict rather than the caller's: an extra key someone
    happened to pass (a whole session row, say) cannot reach the agent.
    """
    if kind is DirectiveKind.ASSIGN_TASK:
        spec = _text(payload, "spec", required=False)
        return {
            "task_id": _text(payload, "task_id"),
            "title": _text(payload, "title"),
            "brief": _text(payload, "brief"),
            "acceptance": _text(payload, "acceptance", required=False),
            "knowledge": _text(payload, "knowledge", required=False),
            "branch": checked_branch(payload.get("branch")),
            # The task's execution spec as ``spec_text`` rendered it at assign:
            # a snapshot, like the brief.
            "spec": spec,
            "spec_sent": _spec_sent(payload, spec),
        }
    if kind is DirectiveKind.WITHDRAW_TASK:
        reason = _text(payload, "reason")
        if reason not in WITHDRAW_REASONS:
            raise DirectiveRejected(f"unknown withdraw reason {reason!r}")
        return {
            "task_id": _text(payload, "task_id"),
            "title": _text(payload, "title"),
            "reason": reason,
        }
    if kind is DirectiveKind.OPERATOR_MESSAGE:
        return {"text": _text(payload, "text")}
    raise DirectiveRejected(f"unknown directive kind {kind!r}")  # pragma: no cover


# The directive's random id: also part of the fence around the brief, so
# whoever wrote the text cannot know it.
DIRECTIVE_ID_BYTES: Final = 8


def new_directive_id() -> str:
    return secrets.token_hex(DIRECTIVE_ID_BYTES)


def brief_tag(directive_id: str) -> str:
    """The fence's delimiter for one directive: its random id makes it unguessable."""
    return f"BEACON-BRIEF-{directive_id}"


async def queue(
    db: AsyncSession,
    actor: Principal,
    kind: DirectiveKind,
    payload: dict[str, Any],
    *,
    session_id: str,
    task_id: str | None,
    assignment_id: str | None,
    settings: Settings,
    now: datetime,
    directive_id: str | None = None,
) -> Directive | None:
    """Put a directive in the outbox for one session (the caller commits).
    ``directive_id``: one the caller drew with ``new_directive_id`` because
    it measured the brief with it (``spec_delivery``); else a new one.

    None, and nothing stored, when directives are switched off: a no-op
    rather than an error, so assigning reads the same either way. (Sending
    an operator's reply is refused earlier, by ``messages.reply_blocked``, so
    it never gets here with directives off.)
    """
    if not settings.directives_enabled:
        return None
    directive = Directive(
        # Random: it is also part of the fence around the brief (see render).
        directive_id=directive_id or new_directive_id(),
        session_id=session_id,
        task_id=task_id,
        assignment_id=assignment_id,
        kind=kind.value,
        payload=validate(kind, payload),
        created_at=now,
        created_by_kind=actor.kind,
        created_by_id=actor.id,
        expires_at=now + timedelta(seconds=settings.directive_ttl_seconds),
    )
    db.add(directive)
    await db.flush()
    return directive


async def cancel(
    db: AsyncSession,
    *,
    now: datetime,
    assignment_id: str | None = None,
    task_id: str | None = None,
    session_id: str | None = None,
    kinds: Iterable[DirectiveKind],
) -> int:
    """Withdraw undelivered directives of ``kinds`` matching every filter
    given; returns how many. Delivered ones are left alone: they have gone,
    and marking them cancelled would make the record say otherwise.
    ``kinds`` has no default, so a cleanup of task directives cannot reach
    an operator's reply by accident."""
    query = update(Directive).where(
        Directive.delivered_at.is_(None),
        Directive.cancelled_at.is_(None),
        Directive.kind.in_([k.value for k in kinds]),
    )
    if assignment_id is not None:
        query = query.where(Directive.assignment_id == assignment_id)
    if task_id is not None:
        query = query.where(Directive.task_id == task_id)
    if session_id is not None:
        query = query.where(Directive.session_id == session_id)
    result = await db.scalars(query.values(cancelled_at=now).returning(Directive.directive_id))
    # nosemgrep: len-all-count -- counts RETURNING rows
    return len(result.all())


def deliverable_kinds(hook: str) -> list[str]:
    return [kind.value for kind, hooks in DELIVERY_HOOKS.items() if hook in hooks]


async def replayed(db: AsyncSession, event_id: str) -> Directive | None:
    """The directive this event already carried, if any."""
    return await db.scalar(select(Directive).where(Directive.delivered_event_id == event_id))


async def next_for(
    db: AsyncSession, session_id: str, hook: str, now: datetime, *, prompt: str | None = None
) -> Directive | None:
    """The oldest directive this hook could carry to this session: not
    delivered, not cancelled, not expired, of a kind this hook can act on.
    A read only; ``claim`` is what takes it.

    On ``UserPromptSubmit`` a brief goes after everything else, and never with
    a ``prompt`` that is the wake-up notice for an operator's reply. Its fixed
    text tells the session to do nothing if no reply follows (it may have been
    cancelled or have expired since), so a brief would be marked delivered and
    then ignored. It waits for that turn's Stop."""
    kinds = deliverable_kinds(hook)
    if announces_reply(prompt):
        kinds = [kind for kind in kinds if kind != DirectiveKind.ASSIGN_TASK.value]
    if not kinds:
        return None
    order: list[ColumnElement[Any]] = [Directive.created_at.asc()]
    if hook == "UserPromptSubmit":
        # False sorts before True.
        order.insert(0, Directive.kind == DirectiveKind.ASSIGN_TASK.value)
    return await db.scalar(
        select(Directive)
        .where(
            Directive.session_id == session_id,
            Directive.delivered_at.is_(None),
            Directive.cancelled_at.is_(None),
            Directive.expires_at > now,
            Directive.kind.in_(kinds),
        )
        .order_by(*order)
        .limit(1)
    )


async def claim(db: AsyncSession, directive_id: str, event_id: str | None, now: datetime) -> bool:
    """Mark one directive delivered by this event (``None``: by a tool call,
    not a hook). False if someone else took it (or cancelled it) first: the
    conditional UPDATE decides."""
    claimed = await db.scalar(
        update(Directive)
        .where(
            Directive.directive_id == directive_id,
            Directive.delivered_at.is_(None),
            Directive.cancelled_at.is_(None),
        )
        .values(delivered_at=now, delivered_event_id=event_id)
        .returning(Directive.directive_id)
    )
    return claimed is not None
