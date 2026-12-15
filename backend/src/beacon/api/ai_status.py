"""GET /api/ai/status: is AI configured, and does the endpoint answer?

200 even when AI is off (as v1's ``/status``): ``configured: false`` is the
answer the panel needs, not an error. The API key is never part of it.
"""

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from beacon.ai.client import AiClient
from beacon.api.deps import CurrentUser, Db, SettingsDep
from beacon.retrieval import embed_job

router = APIRouter(prefix="/ai", tags=["ai"], dependencies=[CurrentUser])


class TierModels(BaseModel):
    """The model of each tier an execution spec suggests
    (BEACON_AI_TIER_MODELS); None where no model is named."""

    fast: str | None = None
    standard: str | None = None
    strong: str | None = None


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
    embed_model: str | None = None
    # The per-conversation switch (BEACON_AI_MODELS), default first.
    models: list[str] = []
    # One line per model of ``models`` for the picker (BEACON_AI_MODEL_NOTES,
    # else the default's and the fast model's role); None: nothing to say.
    # The operator's configuration, not model or session text.
    model_descriptions: dict[str, str | None] = {}
    tier_models: TierModels = Field(default_factory=TierModels)
    # Chunks waiting for a vector (None without an embedding model). A
    # number that only grows means the embedder is down or misconfigured.
    embed_backlog: int | None = None


def get_ai(request: Request) -> AiClient:
    ai: AiClient = request.app.state.ai
    return ai


@router.get("/status", response_model=AiStatus)
async def ai_status(
    request: Request, settings: SettingsDep, db: Db, fresh: bool = False
) -> AiStatus:
    """``fresh=true`` asks the endpoint again instead of taking the cached
    answer (the panel's "Check again"), unless the last check is under 2 s old."""
    ai = get_ai(request)
    if not ai.configured:
        return AiStatus(configured=False)
    reach = await ai.reachability(fresh=fresh)
    return AiStatus(
        configured=True,
        reachable=reach.reachable,
        detail=reach.detail,
        checked_at=reach.checked_at,
        default_model=settings.ai_model,
        fast_model=settings.ai_fast,
        embed_model=settings.ai_embed_model,
        models=settings.ai_model_list,
        model_descriptions=settings.ai_model_descriptions,
        tier_models=TierModels(**settings.ai_tiers),
        embed_backlog=await embed_job.backlog(db) if settings.ai_embed_model else None,
    )
