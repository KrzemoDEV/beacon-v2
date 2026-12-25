"""Beacon's connection to the model endpoints (ADR-033).

Every model call goes through this module, so the key handling, the timeouts
and the failure mapping are decided once. An endpoint is anything that
speaks the OpenAI Chat Completions API (LiteLLM, llama.cpp, Ollama, a hosted
API); models are named by configuration. There are two: the **local** one
(``BEACON_AI_BASE_URL``) and, optionally, **OpenRouter**
(``BEACON_OPENROUTER_*``), a third party.

**Fail closed.** ``BEACON_AI_BASE_URL`` unset means ``AiUnavailable`` from
every call, and nothing is ever sent anywhere. Nothing goes to OpenRouter
unless its key, models and purposes are all set.

**One model, one endpoint, one purpose.** A model name resolves to exactly
one endpoint (``Settings.endpoint_of``), and a model that runs on OpenRouter
is only called for the purposes the operator allowed
(``BEACON_OPENROUTER_PURPOSES``); any other purpose is ``AiFailed`` before a
byte is sent. Embeddings always go to the local endpoint.

**No retries, no fallback.** ``max_retries=0``: a retry would hide that the
model host is off, which the chat must show as "orchestrator offline". A
call for model A never quietly becomes a call for model B, and a call that
fails on one endpoint is never sent to the other.

Two failure kinds, as in v1:

* ``AiUnavailable``: not configured. Nothing the caller did is wrong.
* ``AiFailed``: the call was made and did not work. ``offline`` is True when
  the endpoint could not be reached or answered 502/503/504 (the host or the
  model behind the proxy is down), False for anything else (a bad key, a
  model name the proxy does not know, a malformed answer).

**Traces.** A chat call to OpenRouter passes no model proxy; with
``BEACON_PHOENIX_EXPORT_OPENROUTER`` on it is recorded here and sent to Phoenix
by ``beacon.llm.export`` (masked, in the background, never failing the call).
"""

import asyncio
import logging
import math
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx2
import openai
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from pydantic import SecretStr

from beacon.ai.endpoints import (
    CALLER_ALERT,
    CALLER_CHAT,
    CALLER_SEARCH,
    CALLER_SUMMARY,
    ENDPOINT_LABELS,
    ENDPOINTS,
    LOCAL,
    OPENROUTER,
    EndpointName,
)
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.llm.export import Ending, Outcome, Recording, SpanExporter, Trace
from beacon.models import EMBED_DIMENSIONS

log = logging.getLogger(__name__)


def _no_text(response: Any, endpoint: EndpointName) -> str:
    """Why an answer has no text, as far as the response tells: OpenRouter
    names the provider it routed to (one of many for a model, and the one
    that misbehaved), its finish reason and any error it passed on."""
    message = "the model returned no text"
    if endpoint != OPENROUTER:
        return message
    extra = response.model_extra or {}
    choice = response.choices[0] if response.choices else None
    facts = [
        f"provider {extra.get('provider') or 'unknown'}",
        f"finish_reason {choice.finish_reason if choice else 'none'}",
    ]
    error = (choice.model_extra or {}).get("error") if choice else extra.get("error")
    if isinstance(error, dict) and error.get("message"):
        facts.append(f"error {str(error['message'])[:200]}")
    log.warning("OpenRouter answer without text: %s", ", ".join(facts))
    return f"{message} (OpenRouter: {', '.join(facts)})"


# How long any request may wait for the endpoint's next bytes. The chat may
# wait longer for its first token: see ``stream_chat``.
REQUEST_TIMEOUT_SECONDS = 120.0
# The chat's own clock (BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS, ``ai/loop.py``)
# ends a silent call; the HTTP timeout behind it is this much longer.
READ_MARGIN_SECONDS = 30.0
STATUS_TIMEOUT_SECONDS = 2.0
STATUS_CACHE_SECONDS = 15.0
# A check the panel asks for explicitly (``?fresh=true``) still reuses one
# younger than this: a button pressed in a loop cannot hammer the proxy.
FRESH_FLOOR_SECONDS = 2.0
OFFLINE_STATUSES = frozenset({502, 503, 504})
# An answer that stopped at max_tokens ({} is the limit); a model that thinks
# first spends part of it before it writes.
CUT_OFF = "the answer was cut off at {} tokens (max_tokens; thinking counts against it)"

# Tests point these at the in-process fake servers; None means real HTTP.
transport: httpx2.AsyncBaseTransport | None = None
openrouter_transport: httpx2.AsyncBaseTransport | None = None

# What the panel is told when OpenRouter refuses a call for one of these
# reasons: its own answer is vague ("Provider returned error"), the cause is not.
OPENROUTER_STATUS_MESSAGES = {
    401: "OpenRouter rejected the API key (HTTP 401); check BEACON_OPENROUTER_API_KEY",
    402: "OpenRouter has no credit left for this request (HTTP 402); add credit to the account",
    429: "OpenRouter is rate limiting this key or model (HTTP 429); try again in a moment",
}
# A key shorter than this is not scrubbed from a message: it would match
# ordinary words. Real keys are far longer.
MIN_SCRUBBED_KEY_CHARS = 8


class AiUnavailable(Exception):
    """AI (or the endpoint asked for) is not configured."""


class AiFailed(Exception):
    """A model call was made and did not produce a usable answer."""

    def __init__(self, message: str, *, offline: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.offline = offline


def _reason(exc: Exception) -> str:
    """The readable sentence inside an SDK exception (ported from v1).

    ``str()`` of an ``APIStatusError`` wraps the useful message in a dict
    repr; the parsed body has it plainly, when there is a body at all.
    """
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error", body)
        if isinstance(error, dict):
            message = error.get("message") or error.get("detail")
            if isinstance(message, str) and message:
                return message
        elif isinstance(error, str) and error:
            return error
    return str(exc) or exc.__class__.__name__


def failure(
    exc: Exception, *, endpoint: EndpointName = LOCAL, key: SecretStr | None = None
) -> AiFailed:
    """Map an SDK (or transport) exception to ``AiFailed``.

    ``endpoint`` is where the call went: OpenRouter's failures say so, and its
    401, 402 and 429 get a sentence of ours. ``key`` is that endpoint's key,
    which is replaced if an error text happens to contain it."""
    if isinstance(exc, AiFailed):
        return exc
    failed = _failure(exc, endpoint)
    if key is not None:
        secret = key.get_secret_value()
        if len(secret) >= MIN_SCRUBBED_KEY_CHARS and secret in failed.message:
            return AiFailed(failed.message.replace(secret, "[redacted]"), offline=failed.offline)
    return failed


def _failure(exc: Exception, endpoint: EndpointName) -> AiFailed:
    remote = endpoint == OPENROUTER
    who = ENDPOINT_LABELS[OPENROUTER] if remote else "the model endpoint"
    if isinstance(exc, openai.APITimeoutError):
        return AiFailed(f"{who} did not answer in time", offline=True)
    if isinstance(exc, openai.APIConnectionError | httpx2.TransportError):
        return AiFailed(f"{who} is unreachable ({_reason(exc)})", offline=True)
    if isinstance(exc, openai.APIStatusError):
        offline = exc.status_code in OFFLINE_STATUSES
        if remote and exc.status_code in OPENROUTER_STATUS_MESSAGES:
            return AiFailed(OPENROUTER_STATUS_MESSAGES[exc.status_code])
        prefix = f"{ENDPOINT_LABELS[OPENROUTER]}: " if remote else ""
        return AiFailed(f"{prefix}HTTP {exc.status_code}: {_reason(exc)}", offline=offline)
    return AiFailed(_reason(exc))


@dataclass(frozen=True)
class Reachability:
    reachable: bool
    models: list[str]
    detail: str | None
    # When the endpoint was asked (the answer may come from the cache).
    checked_at: datetime


class AiClient:
    """One per process (``app.state.ai``, or ``shared()`` in the worker).

    The SDK clients are built on first use, so building an ``AiClient`` with
    AI off costs nothing and opens nothing.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._clients: dict[EndpointName, AsyncOpenAI] = {}
        self._status: dict[EndpointName, tuple[float, Reachability]] = {}
        # One check per endpoint at a time: requests that arrive meanwhile
        # take its answer. A slow OpenRouter never holds up the local check.
        self._status_locks = {endpoint: asyncio.Lock() for endpoint in ENDPOINTS}
        # Beacon's OpenRouter calls as Phoenix spans; None when that is off.
        self._exporter = SpanExporter(settings) if settings.phoenix_export_enabled else None

    @property
    def configured(self) -> bool:
        """The local endpoint is set up (the one every feature needs)."""
        return self.settings.ai_enabled

    @property
    def endpoints(self) -> list[EndpointName]:
        """The endpoints that are set up, the local one first."""
        found: list[EndpointName] = [LOCAL] if self.settings.ai_enabled else []
        return found + ([OPENROUTER] if self.settings.openrouter_enabled else [])

    def _key(self, endpoint: EndpointName) -> SecretStr | None:
        if endpoint == OPENROUTER:
            return self.settings.openrouter_api_key
        return self.settings.ai_api_key

    def sdk(self, endpoint: EndpointName = LOCAL) -> AsyncOpenAI:
        if endpoint == OPENROUTER:
            if not self.settings.openrouter_enabled:
                raise AiUnavailable(
                    "OpenRouter is not configured "
                    "(BEACON_OPENROUTER_API_KEY, BEACON_OPENROUTER_MODELS)"
                )
            base_url = self.settings.openrouter_url
            use_transport = openrouter_transport
            headers = {
                name: value
                for name, value in (
                    ("HTTP-Referer", self.settings.openrouter_referer),
                    ("X-Title", self.settings.openrouter_title),
                )
                if value is not None
            }
        else:
            if self.settings.ai_base_url is None:
                raise AiUnavailable("AI is not configured (BEACON_AI_BASE_URL is not set)")
            base_url = self.settings.ai_base_url
            use_transport = transport
            headers = {}
        if endpoint not in self._clients:
            key = self._key(endpoint)
            http_client = None
            if use_transport is not None:
                http_client = httpx2.AsyncClient(
                    transport=use_transport, timeout=REQUEST_TIMEOUT_SECONDS
                )
            self._clients[endpoint] = AsyncOpenAI(
                base_url=base_url,
                # The SDK insists on a key; a local server without one ignores it.
                api_key=key.get_secret_value() if key is not None else "unused",
                timeout=REQUEST_TIMEOUT_SECONDS,
                max_retries=0,
                http_client=http_client,
                default_headers=headers or None,
            )
        return self._clients[endpoint]

    async def close(self) -> None:
        clients, self._clients = list(self._clients.values()), {}
        for sdk in clients:
            await sdk.close()
        if self._exporter is not None:
            await self._exporter.close()

    # --- traces -------------------------------------------------------------------

    def _record(
        self,
        endpoint: EndpointName,
        *,
        model: str,
        caller: str,
        messages: list[dict[str, Any]],
        invocation: dict[str, Any],
    ) -> Recording | None:
        """A recording of the call when it goes to OpenRouter and export is on."""
        if endpoint != OPENROUTER or self._exporter is None:
            return None
        return Recording(model, caller, list(messages), invocation)

    def _export(
        self, recording: Recording | None, *, error: str | None = None, cancelled: bool = False
    ) -> None:
        if recording is not None and self._exporter is not None:
            self._exporter.send(recording, Outcome(utcnow(), error=error, cancelled=cancelled))

    def end_trace(self, trace: Trace, ending: Ending) -> None:
        """Send the span the calls made in ``tracing(trace)`` hang from."""
        if self._exporter is not None:
            self._exporter.end(trace, ending)

    # --- routing ----------------------------------------------------------------

    def route(self, model: str, purpose: str) -> EndpointName:
        """The endpoint a call for ``model`` goes to, for ``purpose``.

        Raises:
            AiFailed: ``model`` runs on OpenRouter and the operator did not
                allow that purpose there. Nothing is sent, and the call is not
                made on the local endpoint instead.
        """
        endpoint = self.settings.endpoint_of(model)
        if endpoint == OPENROUTER:
            if not self.settings.allows(model, purpose):
                raise AiFailed(
                    f"{model} runs on OpenRouter, which is not allowed for {purpose} "
                    "(BEACON_OPENROUTER_PURPOSES)"
                )
            # The one trace of what left the machine (no text, no key).
            log.info("sending a %s request to OpenRouter (model %s)", purpose, model)
        return endpoint

    def _failed_call(
        self, recording: Recording | None, exc: Exception, endpoint: EndpointName
    ) -> AiFailed:
        failed = self._failed(exc, endpoint)
        self._export(recording, error=failed.message)
        return failed

    def _completed(self, recording: Recording | None, response: ChatCompletion) -> None:
        if recording is not None:
            recording.add_completion(response)
            self._export(recording)

    def _failed(self, exc: Exception, endpoint: EndpointName) -> AiFailed:
        failed = failure(exc, endpoint=endpoint, key=self._key(endpoint))
        if endpoint == OPENROUTER:
            log.warning("OpenRouter request failed: %s", failed.message)
        return failed

    # --- status ---------------------------------------------------------------

    async def reachability(
        self, endpoint: EndpointName = LOCAL, *, fresh: bool = False
    ) -> Reachability:
        """Whether the endpoint answers ``GET /models`` within 2 s. Cached
        15 s per endpoint, so a panel polling the status does not hammer the
        proxy; ``fresh`` asks again unless the last check is under 2 s old."""
        max_age = FRESH_FLOOR_SECONDS if fresh else STATUS_CACHE_SECONDS
        async with self._status_locks[endpoint]:
            now = time.monotonic()
            cached = self._status.get(endpoint)
            if cached is not None and now - cached[0] < max_age:
                return cached[1]
            checked_at = utcnow()
            try:
                status_sdk = self.sdk(endpoint).with_options(timeout=STATUS_TIMEOUT_SECONDS)
                page = await status_sdk.models.list()
                result = Reachability(True, [m.id for m in page.data], None, checked_at)
            except AiUnavailable:
                raise
            except Exception as exc:
                result = Reachability(
                    False,
                    [],
                    failure(exc, endpoint=endpoint, key=self._key(endpoint)).message,
                    checked_at,
                )
            self._status[endpoint] = (now, result)
            return result

    # --- chat -------------------------------------------------------------------

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
    ) -> AsyncIterator[ChatCompletionChunk]:
        """The completion's chunks as they arrive; any failure is AiFailed.

        An *async generator*: ``async for chunk in client.stream_chat(...)``.
        The request is only sent when the caller starts iterating.
        """
        endpoint = self.route(model, CALLER_CHAT)
        # The read timeout is per wait for bytes, so it also bounds the silence
        # before the first token: it must not end the call before the chat does.
        silence = self.settings.ai_first_token_timeout_seconds + READ_MARGIN_SECONDS
        read_timeout = max(REQUEST_TIMEOUT_SECONDS, silence)
        sdk = self.sdk(endpoint).with_options(
            timeout=httpx2.Timeout(REQUEST_TIMEOUT_SECONDS, read=read_timeout)
        )
        recording = self._record(
            endpoint,
            model=model,
            caller=CALLER_CHAT,
            messages=messages,
            invocation={
                "max_tokens": max_tokens,
                "stream": True,
                "tools": [t.get("function", {}).get("name") for t in tools or []],
            },
        )
        try:
            # The SDK's overloads want its own TypedDicts for messages and
            # tools; plain dicts are what they are at runtime.
            stream = await sdk.chat.completions.create(  # type: ignore[call-overload]
                model=model,
                messages=messages,
                tools=tools or openai.omit,
                max_tokens=max_tokens,
                stream=True,
                # Ask for token counts in the last chunk (the budget is
                # calibrated from them); servers that ignore it are fine.
                stream_options={"include_usage": True},
                user=CALLER_CHAT,
            )
            async with stream:
                async for chunk in stream:
                    if recording is not None:
                        recording.add_chunk(chunk)
                    yield chunk
        except Exception as exc:  # CancelledError is not an Exception: it passes through
            raise self._failed_call(recording, exc, endpoint) from exc
        except BaseException:
            # Cancelled, or the reader stopped iterating (GeneratorExit).
            self._export(recording, cancelled=True)
            raise
        self._export(recording)

    async def complete_json(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        timeout_seconds: float,
        max_tokens: int = 300,
        caller: str = CALLER_ALERT,
        reasoning_effort: str | None = None,
    ) -> str:
        """One non-streamed completion constrained to a JSON schema; its text
        (the alert one-liners; an execution spec with ``caller=CALLER_SPEC``).

        ``reasoning_effort`` ("low", "medium", "high") is sent to OpenRouter
        only (its ``reasoning`` field): a model that thinks first spends its
        thinking from ``max_tokens``, and a long think leaves no room for the
        answer. The local endpoint gets nothing it might reject.
        """
        endpoint = self.route(model, caller)
        extra: dict[str, Any] = {}
        if reasoning_effort is not None and endpoint == OPENROUTER:
            extra["extra_body"] = {"reasoning": {"effort": reasoning_effort}}
        # The SDK's own per-request timeout, not asyncio's: it closes the
        # HTTP request cleanly.
        sdk = self.sdk(endpoint).with_options(timeout=timeout_seconds)
        recording = self._record(
            endpoint,
            model=model,
            caller=caller,
            messages=messages,
            invocation={
                "max_tokens": max_tokens,
                "response_format": "json_schema",
                "reasoning_effort": reasoning_effort,
            },
        )
        try:
            response = await sdk.chat.completions.create(  # type: ignore[call-overload]
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "schema": schema, "strict": True},
                },
                user=caller,
                **extra,
            )
        except Exception as exc:
            raise self._failed_call(recording, exc, endpoint) from exc
        except BaseException:
            self._export(recording, cancelled=True)
            raise
        self._completed(recording, response)
        # Cut off at max_tokens, the JSON is unfinished (or not begun, when
        # the thinking took it all): say so rather than leave the caller to
        # find it broken.
        if response.choices and response.choices[0].finish_reason == "length":
            raise AiFailed(CUT_OFF.format(max_tokens))
        if not response.choices or not response.choices[0].message.content:
            raise AiFailed(_no_text(response, endpoint))
        return str(response.choices[0].message.content)

    async def complete_text(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 800,
        caller: str = CALLER_SUMMARY,
        timeout_seconds: float | None = None,
        whole: bool = False,
        reasoning_effort: str | None = None,
    ) -> str:
        """One non-streamed plain-text completion (the chat summariser; an
        OpenRouter model review with ``caller=CALLER_REVIEW``).

        ``whole``: an answer cut off at ``max_tokens`` is ``AiFailed``, not
        returned (a review's JSON would be unfinished). ``reasoning_effort``:
        as in ``complete_json``, sent to OpenRouter only."""
        endpoint = self.route(model, caller)
        extra: dict[str, Any] = {}
        if reasoning_effort is not None and endpoint == OPENROUTER:
            extra["extra_body"] = {"reasoning": {"effort": reasoning_effort}}
        sdk = self.sdk(endpoint)
        if timeout_seconds is not None:
            sdk = sdk.with_options(timeout=timeout_seconds)
        recording = self._record(
            endpoint,
            model=model,
            caller=caller,
            messages=messages,
            invocation={"max_tokens": max_tokens, "reasoning_effort": reasoning_effort},
        )
        try:
            response = await sdk.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                max_tokens=max_tokens,
                user=caller,
                **extra,
            )
        except Exception as exc:
            raise self._failed_call(recording, exc, endpoint) from exc
        except BaseException:
            self._export(recording, cancelled=True)
            raise
        self._completed(recording, response)
        if whole and response.choices and response.choices[0].finish_reason == "length":
            raise AiFailed(CUT_OFF.format(max_tokens))
        if not response.choices or not response.choices[0].message.content:
            raise AiFailed(_no_text(response, endpoint))
        return str(response.choices[0].message.content)

    # --- embeddings ---------------------------------------------------------------

    async def embed(
        self, texts: list[str], *, query: bool = False, caller: str = CALLER_SEARCH
    ) -> list[list[float]]:
        """L2-normalised 1024-d vectors, one per text.

        ``query=True`` prepends ``BEACON_AI_EMBED_QUERY_PREFIX``: some
        embedders are trained with an instruction on the query side only, so
        documents are embedded without it and searches with it. The indexer
        passes ``caller=CALLER_KB_INDEX``.
        """
        model = self.settings.ai_embed_model
        if model is None:
            raise AiUnavailable("no embedding model is configured (BEACON_AI_EMBED_MODEL)")
        prefix = self.settings.ai_embed_query_prefix if query else ""
        try:
            # Always the local endpoint: embeddings read the whole history and
            # are never a purpose OpenRouter may serve (``REMOTE_PURPOSES``).
            response = await self.sdk(LOCAL).embeddings.create(
                model=model, input=[prefix + text for text in texts], user=caller
            )
        except Exception as exc:
            raise self._failed(exc, LOCAL) from exc
        rows = sorted(response.data, key=lambda item: item.index)
        if len(rows) != len(texts):
            raise AiFailed(f"asked for {len(texts)} embeddings, got {len(rows)}")
        vectors = []
        for row in rows:
            if len(row.embedding) != EMBED_DIMENSIONS:
                raise AiFailed(
                    f"the embedding model returned {len(row.embedding)} dimensions; Beacon "
                    f"stores {EMBED_DIMENSIONS} (see README: embeddings)"
                )
            vectors.append(normalise(row.embedding))
        return vectors


def normalise(vector: list[float]) -> list[float]:
    """Scale to length 1, so cosine distance is the same for every model."""
    length = math.sqrt(sum(v * v for v in vector))
    if length == 0:
        return vector
    return [v / length for v in vector]


_shared: dict[int, AiClient] = {}


def shared(settings: Settings) -> AiClient:
    """A process-wide client for code without an app (the worker's jobs).
    Keyed by the settings object, so tests with their own settings get their
    own client."""
    client = _shared.get(id(settings))
    if client is None or client.settings is not settings:
        client = _shared[id(settings)] = AiClient(settings)
    return client


async def close_shared() -> None:
    """Close the process-wide clients (the worker's shutdown): the SDK
    connections, and the trace exports still in flight."""
    clients = list(_shared.values())
    _shared.clear()
    for client in clients:
        await client.close()
