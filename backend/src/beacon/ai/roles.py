"""AI roles: the model each job of the AI runs on (Settings -> AI).

A role has an optional model; None means the role's default:

* ``orchestrator`` (and a custom role): ``BEACON_AI_MODEL``, or, for any other
  role, the orchestrator's model;
* ``summarizer`` and ``alerter``: ``BEACON_AI_FAST_MODEL`` (else ``BEACON_AI_MODEL``);
* ``embedder``: ``BEACON_AI_EMBED_MODEL``, read only;
* ``spec_generator`` and ``adr_writer``: the orchestrator's model;
* ``reviewer``: ``BEACON_REVIEW_AI_MODEL`` (else the first OpenRouter model).

A model chosen for a role must be one of the offered models; the reviewer's
are those of the review endpoint (``BEACON_REVIEW_AI_MODEL``,
``BEACON_REVIEW_AI_MODELS``), a separate one the chat never uses, and the
OpenRouter models once ``beacon.review`` is allowed, so the reviewer cannot be
the orchestrator. An OpenRouter model must also be allowed
for the role's purpose (``BEACON_OPENROUTER_PURPOSES``); a default that is
not (the orchestrator's OpenRouter model for the spec generator) falls back
to ``BEACON_AI_MODEL``.
Exactly one role is the orchestrator.
"""

import re
from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.ai.endpoints import (
    CALLER_ADR,
    CALLER_ALERT,
    CALLER_CHAT,
    CALLER_SPEC,
    CALLER_SUMMARY,
)
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.errors import Conflict, Forbidden, NotFound, Unprocessable
from beacon.models import AiRole

ORCHESTRATOR = "orchestrator"
SUMMARIZER = "summarizer"
SPEC_GENERATOR = "spec_generator"
ADR_WRITER = "adr_writer"
REVIEWER = "reviewer"
ALERTER = "alerter"
EMBEDDER = "embedder"

# Roles whose model the operator cannot change here: the embedder's output size is
# fixed by the database (changing it means a migration and re-embedding).
FIXED_MODEL = frozenset({EMBEDDER})

ROLE_ID = re.compile(r"[a-z][a-z0-9_]{1,39}")

# What a role's calls are sent as (the OpenAI user field, and what
# BEACON_OPENROUTER_PURPOSES allows); a custom role is a chat one.
_PURPOSES = {
    SUMMARIZER: CALLER_SUMMARY,
    ALERTER: CALLER_ALERT,
    SPEC_GENERATOR: CALLER_SPEC,
    ADR_WRITER: CALLER_ADR,
}


def purpose_of(role_id: str) -> str:
    return _PURPOSES.get(role_id, CALLER_CHAT)


def models_for_role(settings: Settings, role_id: str) -> list[str]:
    """The offered models ``role_id`` may choose."""
    if role_id == REVIEWER:
        return settings.review_model_list
    return settings.models_for(purpose_of(role_id))


def _require_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the operator can change the AI roles")


# (role_id, label, description): the roles the code itself uses.
BUILTINS = [
    (ORCHESTRATOR, "Orchestrator", "Answers in the chat and proposes actions."),
    (SUMMARIZER, "Summarizer", "Summaries of old chat messages."),
    (ALERTER, "Alerter", "One-line alert texts for sessions that need you."),
    (SPEC_GENERATOR, "Spec generator", "Writes execution specs for tasks."),
    (ADR_WRITER, "ADR writer", "Drafts ADR pages for accepted decisions."),
    (REVIEWER, "Reviewer", "Reviews pull requests."),
    (
        EMBEDDER,
        "Embedder",
        "Vectors for search and the KB. Set by BEACON_AI_EMBED_MODEL.",
    ),
]


async def ensure_builtins(db: AsyncSession) -> None:
    """Insert the built-in roles that are missing (a fresh database has none;
    the caller commits). The orchestrator flag goes to the built-in
    orchestrator only while no role holds it."""
    has_orchestrator = await db.scalar(select(AiRole.role_id).where(AiRole.orchestrator).limit(1))
    now = utcnow()
    rows = [
        {
            "role_id": role_id,
            "label": label,
            "description": description,
            "builtin": True,
            "orchestrator": role_id == ORCHESTRATOR and has_orchestrator is None,
            "updated_at": now,
        }
        for role_id, label, description in BUILTINS
    ]
    await db.execute(insert(AiRole).values(rows).on_conflict_do_nothing(index_elements=["role_id"]))


async def list_roles(db: AsyncSession) -> Sequence[AiRole]:
    await ensure_builtins(db)
    # Built-ins first, then custom roles by name.
    statement = select(AiRole).order_by(AiRole.builtin.desc(), AiRole.role_id)
    return (await db.scalars(statement, execution_options={"populate_existing": True})).all()


def default_model(settings: Settings, role_id: str, orchestrator: str | None) -> str | None:
    """The model of a role that has none chosen."""
    if role_id in (SUMMARIZER, ALERTER):
        return settings.ai_fast
    if role_id == EMBEDDER:
        return settings.ai_embed_model
    if role_id == REVIEWER:
        return settings.review_default_model
    if role_id == ORCHESTRATOR:
        return settings.ai_model
    return _offered(settings, orchestrator, purpose_of(role_id)) or settings.ai_model


def usable_choice(settings: Settings, row: AiRole) -> str | None:
    """The model the operator chose for ``row``, if it can still be used."""
    if row.model is None or row.role_id in FIXED_MODEL:
        return None
    if row.role_id == REVIEWER:
        return row.model if row.model in settings.review_model_list else None
    return _offered(settings, row.model, purpose_of(row.role_id))


def _offered(settings: Settings, model: str | None, purpose: str) -> str | None:
    """``model`` if it is still offered for ``purpose``, else None (a role's
    choice outlives a change of ``BEACON_AI_MODELS`` or
    ``BEACON_OPENROUTER_PURPOSES``; it then falls back to the default)."""
    return model if model is not None and model in settings.models_for(purpose) else None


async def orchestrator_model(db: AsyncSession, settings: Settings) -> str | None:
    """The model that answers in the chat."""
    row = await db.scalar(
        select(AiRole).where(AiRole.orchestrator), execution_options={"populate_existing": True}
    )
    chosen = _offered(settings, row.model, CALLER_CHAT) if row is not None else None
    return chosen or settings.ai_model


async def model_for_role(db: AsyncSession, settings: Settings, role_id: str) -> str | None:
    """The model ``role_id`` runs on now: its choice, else its default."""
    row = await db.get(AiRole, role_id, populate_existing=True)
    chosen = usable_choice(settings, row) if row is not None else None
    if chosen is not None:
        return chosen
    return default_model(settings, role_id, await orchestrator_model(db, settings))


def _check_model(settings: Settings, role_id: str, model: str) -> None:
    if role_id == REVIEWER:
        on_endpoint = settings.review_model_list
        if model not in on_endpoint:
            listed = ", ".join(on_endpoint) or "none: the review model is off"
            raise Unprocessable(f"{model!r} is not one of the review models ({listed})")
        return
    if model not in settings.ai_model_list:
        offered = ", ".join(settings.ai_model_list) or "none: AI is not configured"
        raise Unprocessable(f"{model!r} is not one of the offered models ({offered})")
    purpose = purpose_of(role_id)
    if not settings.allows(model, purpose):
        raise Unprocessable(
            f"{model} runs on OpenRouter, which is not allowed for {purpose} "
            "(BEACON_OPENROUTER_PURPOSES)"
        )


async def _get(db: AsyncSession, role_id: str) -> AiRole:
    await ensure_builtins(db)
    row = await db.get(AiRole, role_id, populate_existing=True, with_for_update=True)
    if row is None:
        raise NotFound(f"no AI role {role_id!r}")
    return row


def _record(
    db: AsyncSession, actor: Principal, action: str, role_id: str, **detail: object
) -> None:
    audit.record(
        db, actor, action, target=role_id, payload={"role": role_id, **detail}, detail=role_id
    )


async def create_role(
    db: AsyncSession,
    actor: Principal,
    settings: Settings,
    *,
    role_id: str,
    label: str,
    description: str,
    model: str | None,
) -> AiRole:
    _require_human(actor)
    await ensure_builtins(db)
    if not ROLE_ID.fullmatch(role_id):
        raise Unprocessable("a role id is 2-40 characters: a lowercase letter, then a-z, 0-9, _")
    if await db.get(AiRole, role_id) is not None:
        raise Conflict(f"the role {role_id!r} exists")
    if model is not None:
        _check_model(settings, role_id, model)
    row = AiRole(
        role_id=role_id,
        label=label.strip() or role_id,
        description=description.strip(),
        model=model,
        builtin=False,
        orchestrator=False,
        updated_at=utcnow(),
    )
    db.add(row)
    await db.flush()
    _record(db, actor, "ai_role.created", role_id, model=model)
    return row


async def update_role(
    db: AsyncSession,
    actor: Principal,
    settings: Settings,
    role_id: str,
    *,
    set_model: bool,
    model: str | None,
    orchestrator: bool | None,
    label: str | None,
    description: str | None,
) -> AiRole:
    """Change a role (the caller commits). ``set_model`` tells a model set to
    None (back to the default) from a model left out."""
    _require_human(actor)
    row = await _get(db, role_id)
    if role_id in FIXED_MODEL and (set_model or orchestrator is not None):
        raise Conflict(f"the {role_id} model is set by the environment, not here")
    if set_model and model is not None:
        _check_model(settings, role_id, model)
    if orchestrator and role_id == REVIEWER:
        raise Conflict(
            "the reviewer's models are on the review endpoint, which the chat never uses"
        )
    if orchestrator is False and row.orchestrator:
        raise Conflict("one role must be the orchestrator: make another role the orchestrator")
    if (label is not None or description is not None) and row.builtin:
        raise Conflict("the built-in roles keep their name and description")
    if set_model:
        row.model = model
    if label is not None:
        row.label = label.strip() or row.label
    if description is not None:
        row.description = description.strip()
    if orchestrator and not row.orchestrator:
        # Clear the old one first: the unique index allows only one.
        await db.execute(update(AiRole).where(AiRole.orchestrator).values(orchestrator=False))
        row.orchestrator = True
    row.updated_at = utcnow()
    await db.flush()
    _record(db, actor, "ai_role.changed", role_id, model=row.model, orchestrator=row.orchestrator)
    return row


async def delete_role(db: AsyncSession, actor: Principal, role_id: str) -> None:
    _require_human(actor)
    row = await _get(db, role_id)
    if row.builtin:
        raise Conflict("a built-in role cannot be deleted")
    if row.orchestrator:
        raise Conflict("the orchestrator cannot be deleted: make another role the orchestrator")
    await db.delete(row)
    await db.flush()
    _record(db, actor, "ai_role.deleted", role_id)
