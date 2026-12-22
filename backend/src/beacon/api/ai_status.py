"""GET /api/ai/status: is AI configured, and does each endpoint answer?

200 even when AI is off (as v1's ``/status``): ``configured: false`` is the
answer the panel needs, not an error. The API keys are never part of it.

``reachable``, ``detail`` and ``checked_at`` at the top describe the local
endpoint, as they always did; ``endpoints`` has one entry per configured
endpoint (the local one and, if set up, OpenRouter), each asked and cached on
its own.
"""

import asyncio
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from beacon.ai import roles
from beacon.ai.client import AiClient
from beacon.ai.endpoints import ENDPOINT_LABELS, OPENROUTER, EndpointName
from beacon.api.deps import CurrentUser, Db, SettingsDep
from beacon.config import Settings
from beacon.retrieval import embed_job

router = APIRouter(prefix="/ai", tags=["ai"], dependencies=[CurrentUser])


class TierModels(BaseModel):
    """The model of each tier an execution spec suggests
    (BEACON_AI_TIER_MODELS); None where no model is named."""

    fast: str | None = None
    standard: str | None = None
    strong: str | None = None


class EndpointStatus(BaseModel):
    """One model endpoint: whether it answers, and what Beacon expects of it."""

    endpoint: EndpointName
    label: str
    # True for a third party (OpenRouter): what is sent there leaves the network.
    remote: bool
    reachable: bool
    # Why it is not reachable, in the endpoint's words (never a key).
    detail: str | None
    # When the endpoint was last asked (the answer is cached for 15 s).
    checked_at: datetime
    # The offered models that run on this endpoint.
    models: list[str]
    # Of those, the ones the endpoint did not list in ``GET /models`` (a
    # typo, or a model taken off). Empty when it is not reachable.
    unlisted_models: list[str]
    # The purposes the endpoint may serve; None for the local one, which serves all.
    purposes: list[str] | None


class AiStatus(BaseModel):
    configured: bool
    # None when not configured (nothing was asked).
    reachable: bool | None = None
    # Why it is not reachable, in the endpoint's words.
    detail: str | None = None
    # When the endpoint was last asked (the answer is cached for 15 s);
    # None when not configured.
    checked_at: datetime | None = None
    default_model: str | None = None
    fast_model: str | None = None
    # The spec_generator role's model: what the spec panel offers first.
    spec_model: str | None = None
    # The models of ``models`` the spec panel offers: OpenRouter ones only
    # when BEACON_OPENROUTER_PURPOSES allows beacon.spec.
    spec_models: list[str] = []
    # The adr_writer role's model and the models the ADR draft dialog
    # offers (OpenRouter ones only when beacon.adr is allowed).
    adr_model: str | None = None
    adr_models: list[str] = []
    embed_model: str | None = None
    # The per-conversation switch (BEACON_AI_MODELS), default first.
    models: list[str] = []
    # One line per model of ``models`` for the picker (BEACON_AI_MODEL_NOTES,
    # else the default's and the fast model's role); None: nothing to say.
    # The operator's configuration, not model or session text.
    model_descriptions: dict[str, str | None] = {}
    # Where each model of ``models`` runs, for the picker's "remote" mark.
    model_endpoints: dict[str, EndpointName] = {}
    # Each configured endpoint's own check, the local one first.
    endpoints: list[EndpointStatus] = []
    tier_models: TierModels = Field(default_factory=TierModels)
    # Chunks waiting for a vector (None without an embedding model). A
    # number that only grows means the embedder is down or misconfigured.
    embed_backlog: int | None = None


def get_ai(request: Request) -> AiClient:
    ai: AiClient = request.app.state.ai
    return ai


async def _endpoint_status(
    ai: AiClient, settings: Settings, endpoint: EndpointName, fresh: bool
) -> EndpointStatus:
    reach = await ai.reachability(endpoint, fresh=fresh)
    models = [m for m in settings.ai_model_list if settings.endpoint_of(m) == endpoint]
    remote = endpoint == OPENROUTER
    return EndpointStatus(
        endpoint=endpoint,
        label=ENDPOINT_LABELS[endpoint],
        remote=remote,
        reachable=reach.reachable,
        detail=reach.detail,
        checked_at=reach.checked_at,
        models=models,
        unlisted_models=[m for m in models if m not in reach.models] if reach.reachable else [],
        purposes=sorted(settings.openrouter_purpose_set) if remote else None,
    )


@router.get("/status", response_model=AiStatus)
async def ai_status(
    request: Request, settings: SettingsDep, db: Db, fresh: bool = False
) -> AiStatus:
    """``fresh=true`` asks the endpoints again instead of taking the cached
    answer (the panel's "Check again"), unless the last check is under 2 s old."""
    ai = get_ai(request)
    if not ai.configured:
        return AiStatus(configured=False)
    # Both at once: each has its own 2 s timeout, so a slow OpenRouter does
    # not make the local answer later than it would be.
    checked = await asyncio.gather(
        *(_endpoint_status(ai, settings, endpoint, fresh) for endpoint in ai.endpoints)
    )
    reach = checked[0]
    return AiStatus(
        configured=True,
        reachable=reach.reachable,
        detail=reach.detail,
        checked_at=reach.checked_at,
        endpoints=list(checked),
        model_endpoints=settings.ai_model_endpoints,
        default_model=await roles.orchestrator_model(db, settings),
        fast_model=settings.ai_fast,
        spec_model=await roles.model_for_role(db, settings, roles.SPEC_GENERATOR),
        embed_model=settings.ai_embed_model,
        models=settings.ai_model_list,
        spec_models=roles.models_for_role(settings, roles.SPEC_GENERATOR),
        adr_model=await roles.model_for_role(db, settings, roles.ADR_WRITER),
        adr_models=roles.models_for_role(settings, roles.ADR_WRITER),
        model_descriptions=settings.ai_model_descriptions,
        tier_models=TierModels(**settings.ai_tiers),
        embed_backlog=await embed_job.backlog(db) if settings.ai_embed_model else None,
    )
