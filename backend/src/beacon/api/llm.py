"""GET /api/llm/*: the LLM calls a Phoenix server has traced (read only).

``/llm/status`` answers 200 even when the link is off, like ``/ai/status``.
``/llm/summary`` totals the calls of a window (counts, tokens, durations).
The list carries metadata only; the prompt and answer text is served by the
detail of one call, clipped. All of that text is untrusted data: a model or a
user wrote it, and the panel must show it as text, never as markup. Every text
that leaves here has its secrets replaced first (``beacon.llm.masking``);
Phoenix keeps the original.
"""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from beacon.ai.endpoints import LOCAL, OPENROUTER, EndpointName
from beacon.api.deps import CurrentUser, SettingsDep
from beacon.api.params import UrlText
from beacon.config import Settings
from beacon.errors import BadGateway, Conflict, NotFound, Unprocessable
from beacon.llm.masking import mask_calls, mask_detail
from beacon.llm.phoenix import InvalidCursor, PhoenixClient, PhoenixError
from beacon.llm.spans import SPAN_ID_PATTERN, CallStatus
from beacon.llm.summary import SummaryWindow

router = APIRouter(prefix="/llm", tags=["llm"], dependencies=[CurrentUser])

MAX_CURSOR_CHARS = 2048
# What the panel is told when the tracing server fails; the cause goes to the log.
UPSTREAM_FAILED = "the tracing server did not answer"


class LlmStatus(BaseModel):
    configured: bool
    # None when not configured (nothing was asked).
    reachable: bool | None
    # Why it is not reachable, in Beacon's words; never the server's.
    detail: str | None
    project: str | None
    # Where a human opens Phoenix; None when BEACON_PHOENIX_BROWSE_URL is unset.
    browse_url: str | None
    # When the server was last asked (the answer is cached for 15 s); None
    # when not configured.
    checked_at: datetime | None


class LlmCall(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    span_id: str
    trace_id: str
    started_at: datetime
    duration_ms: int | None
    # What the client asked for (an alias such as "orchestrator") ...
    model: str | None
    # ... and the model id the provider actually served.
    upstream_model: str | None
    status: CallStatus
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    # What the provider charged, in US dollars; None when the trace says nothing
    # (a call through a proxy that records no cost, or traced before Beacon did).
    cost_usd: float | None
    # Who sent it: the name the client gave in the OpenAI ``user`` field
    # (Beacon's own requests say "beacon.chat", "beacon.review", ...), else
    # the address the proxy recorded.
    caller: str | None
    route: str | None
    # False when the server recorded no prompt/answer text.
    content_captured: bool
    # The call's trace page in Phoenix; None without BEACON_PHOENIX_BROWSE_URL.
    url: str | None
    # Which of Beacon's endpoints the model is configured on, by its name (the
    # span records no address); None for a model Beacon does not know, such as
    # another client's of the same proxy.
    endpoint: EndpointName | None = None


class LlmMessage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str
    # Tool calls appear as lines ``name(arguments)``.
    text: str
    # True when the text was cut at the limit.
    truncated: bool


class LlmCallDetail(LlmCall):
    input: list[LlmMessage]
    output: list[LlmMessage]


class LlmCallPage(BaseModel):
    calls: list[LlmCall]
    # Pass it back as ``cursor`` for the next (older) page; None at the end.
    next_cursor: str | None


# The summary's parts (see ``beacon.llm.summary``); read from its dataclasses.
class _FromAttributes(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LlmCallCounts(_FromAttributes):
    total: int
    ok: int
    error: int
    unknown: int


class LlmModelErrors(_FromAttributes):
    model: str | None
    errors: int
    # All calls of that model in the window.
    calls: int


class LlmLargestCall(_FromAttributes):
    span_id: str
    total_tokens: int


class LlmTokens(_FromAttributes):
    prompt: int
    completion: int
    total: int
    # Calls that recorded no token count (not part of the sums).
    calls_without_counts: int
    largest: LlmLargestCall | None


class LlmModelDuration(_FromAttributes):
    model: str | None
    calls: int
    # Nearest-rank percentiles; None when no call of the model has a duration.
    p50_ms: int | None
    p95_ms: int | None


class LlmDurations(_FromAttributes):
    p50_ms: int | None
    p95_ms: int | None
    # Most calls first.
    by_model: list[LlmModelDuration]


class LlmSummary(_FromAttributes):
    since: datetime
    until: datetime
    # When the calls were read (the summary is reused for about a minute).
    computed_at: datetime
    # False when only the newest calls were read (more than 5,000 in the
    # window, or the server was slow): the numbers cover those.
    complete: bool
    calls: LlmCallCounts
    # Only models with at least one failed call, most errors first.
    errors_by_model: list[LlmModelErrors]
    tokens: LlmTokens
    duration: LlmDurations


def endpoint_of_call(
    settings: Settings, model: str | None, upstream_model: str | None
) -> EndpointName | None:
    """The endpoint Beacon configured ``model`` on. A call through a proxy that
    forwards to OpenRouter is named by either the alias or the OpenRouter id."""
    remote = settings.openrouter_model_list
    if (model is not None and model in remote) or (
        upstream_model is not None and upstream_model in remote
    ):
        return OPENROUTER
    local = {*settings.local_model_list, settings.ai_fast, settings.ai_embed_model}
    return LOCAL if model is not None and model in local else None


def get_phoenix(request: Request) -> PhoenixClient:
    phoenix: PhoenixClient = request.app.state.phoenix
    return phoenix


def _configured(request: Request) -> PhoenixClient:
    phoenix = get_phoenix(request)
    if not phoenix.configured:
        raise Conflict("LLM call traces are not configured (BEACON_PHOENIX_URL is not set)")
    return phoenix


@router.get("/status", response_model=LlmStatus)
async def llm_status(request: Request, fresh: bool = False) -> LlmStatus:
    """``fresh=true`` asks the server again instead of taking the cached
    answer (the panel's "Retry"), unless the last check is under 2 s old."""
    phoenix = get_phoenix(request)
    if not phoenix.configured:
        return LlmStatus(
            configured=False,
            reachable=None,
            detail=None,
            project=None,
            browse_url=None,
            checked_at=None,
        )
    reach = await phoenix.reachability(fresh=fresh)
    return LlmStatus(
        configured=True,
        reachable=reach.reachable,
        detail=reach.detail,
        project=phoenix.settings.phoenix_project,
        browse_url=phoenix.settings.phoenix_browse_url,
        checked_at=reach.checked_at,
    )


@router.get("/summary", response_model=LlmSummary)
async def llm_summary(request: Request, window: SummaryWindow = "24h") -> LlmSummary:
    """Totals over the calls of the last hour, day or week: counts by status,
    errors by model, tokens and durations. Numbers only, no prompt text."""
    phoenix = _configured(request)
    try:
        summary = await phoenix.summaries.get(window)
    except PhoenixError:
        raise BadGateway(UPSTREAM_FAILED) from None
    return LlmSummary.model_validate(summary)


@router.get("/calls", response_model=LlmCallPage)
async def list_calls(
    request: Request,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[UrlText | None, Query(min_length=1, max_length=MAX_CURSOR_CHARS)] = None,
) -> LlmCallPage:
    """One page of calls, newest first, metadata only."""
    phoenix = _configured(request)
    try:
        page = await phoenix.list_calls(limit=limit, cursor=cursor)
    except InvalidCursor as exc:
        raise Unprocessable(exc.reason) from None
    except PhoenixError:
        raise BadGateway(UPSTREAM_FAILED) from None
    # A hundred calls whose fields each end in "…" take a while to scan (the
    # scanner then looks for a cut secret): not on the event loop either.
    calls = await run_in_threadpool(mask_calls, page.calls)
    return LlmCallPage(
        calls=[
            LlmCall.model_validate(call).model_copy(
                update={"endpoint": endpoint_of_call(settings, call.model, call.upstream_model)}
            )
            for call in calls
        ],
        next_cursor=page.next_cursor,
    )


@router.get("/calls/{span_id}", response_model=LlmCallDetail)
async def get_call(
    request: Request,
    settings: SettingsDep,
    # The id goes into a request to the tracing server: only 16 hex digits pass.
    span_id: Annotated[str, Path(pattern=f"^{SPAN_ID_PATTERN}$")],
) -> LlmCallDetail:
    """One call with its prompt and answer, each message clipped and masked."""
    phoenix = _configured(request)
    try:
        detail = await phoenix.get_call(span_id)
    except PhoenixError:
        raise BadGateway(UPSTREAM_FAILED) from None
    if detail is None:
        raise NotFound("the tracing server has no such call")
    # A big call takes a while to scan: not on the event loop.
    detail = await run_in_threadpool(mask_detail, detail)
    return LlmCallDetail(
        **asdict(detail.call),
        endpoint=endpoint_of_call(settings, detail.call.model, detail.call.upstream_model),
        input=[LlmMessage.model_validate(m) for m in detail.input],
        output=[LlmMessage.model_validate(m) for m in detail.output],
    )
