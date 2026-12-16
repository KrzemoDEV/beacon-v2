"""Beacon's one connection to the model endpoint (ADR-033).

Every model call goes through this module, so the key handling, the timeouts
and the failure mapping are decided once. The endpoint is anything that
speaks the OpenAI Chat Completions API (LiteLLM, llama.cpp, Ollama, a hosted
API); models are named by configuration.

**Fail closed.** ``BEACON_AI_BASE_URL`` unset means ``AiUnavailable`` from
every call, and nothing is ever sent anywhere.

**No retries, no fallback.** ``max_retries=0``: a retry would hide that the
model host is off, which the chat must show as "orchestrator offline". And a
call for model A never quietly becomes a call for model B.

Two failure kinds, as in v1:

* ``AiUnavailable``: not configured. Nothing the caller did is wrong.
* ``AiFailed``: the call was made and did not work. ``offline`` is True when
  the endpoint could not be reached or answered 502/503/504 (the host or the
  model behind the proxy is down), False for anything else (a bad key, a
  model name the proxy does not know, a malformed answer).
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
from openai.types.chat import ChatCompletionChunk

from beacon.clock import utcnow
from beacon.config import Settings
from beacon.models import EMBED_DIMENSIONS

log = logging.getLogger(__name__)

# A model may take this long to produce its first token (a local model being
# loaded can take a while) before the chat calls it offline.
REQUEST_TIMEOUT_SECONDS = 120.0
STATUS_TIMEOUT_SECONDS = 2.0
STATUS_CACHE_SECONDS = 15.0
# A check the panel asks for explicitly (``?fresh=true``) still reuses one
# younger than this: a button pressed in a loop cannot hammer the proxy.
FRESH_FLOOR_SECONDS = 2.0
OFFLINE_STATUSES = frozenset({502, 503, 504})

# Every request names its purpose in the OpenAI ``user`` field, so a traced
# call says "beacon.chat" instead of the server's address (``llm/spans.py``
# reads it back). Fixed words, never a person, a secret or session text.
CALLER_CHAT = "beacon.chat"
CALLER_ALERT = "beacon.alert"
CALLER_SUMMARY = "beacon.summary"
CALLER_SEARCH = "beacon.search"
CALLER_KB_INDEX = "beacon.kb-index"
CALLER_SPEC = "beacon.spec"

# Tests point this at the in-process fake server; None means real HTTP.
transport: httpx2.AsyncBaseTransport | None = None


class AiUnavailable(Exception):
    """AI is not configured (BEACON_AI_BASE_URL unset)."""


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


def failure(exc: Exception) -> AiFailed:
    """Map an SDK (or transport) exception to ``AiFailed``."""
    if isinstance(exc, AiFailed):
        return exc
    if isinstance(exc, openai.APITimeoutError):
        return AiFailed("the model endpoint did not answer in time", offline=True)
    if isinstance(exc, openai.APIConnectionError | httpx2.TransportError):
        return AiFailed(f"the model endpoint is unreachable ({_reason(exc)})", offline=True)
    if isinstance(exc, openai.APIStatusError):
        offline = exc.status_code in OFFLINE_STATUSES
        return AiFailed(f"HTTP {exc.status_code}: {_reason(exc)}", offline=offline)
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

    The SDK client is built on first use, so building an ``AiClient`` with
    AI off costs nothing and opens nothing.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncOpenAI | None = None
        self._status: tuple[float, Reachability] | None = None
        # One check at a time: requests that arrive meanwhile take its answer.
        self._status_lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self.settings.ai_enabled

    def sdk(self) -> AsyncOpenAI:
        if self.settings.ai_base_url is None:
            raise AiUnavailable("AI is not configured (BEACON_AI_BASE_URL is not set)")
        if self._client is None:
            key = self.settings.ai_api_key
            http_client = None
            if transport is not None:
                http_client = httpx2.AsyncClient(
                    transport=transport, timeout=REQUEST_TIMEOUT_SECONDS
                )
            self._client = AsyncOpenAI(
                base_url=self.settings.ai_base_url,
                # The SDK insists on a key; a local server without one ignores it.
                api_key=key.get_secret_value() if key is not None else "unused",
                timeout=REQUEST_TIMEOUT_SECONDS,
                max_retries=0,
                http_client=http_client,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    # --- status ---------------------------------------------------------------

    async def reachability(self, *, fresh: bool = False) -> Reachability:
        """Whether the endpoint answers ``GET /models`` within 2 s. Cached
        15 s, so a panel polling the status does not hammer the proxy;
        ``fresh`` asks again unless the last check is under 2 s old."""
        max_age = FRESH_FLOOR_SECONDS if fresh else STATUS_CACHE_SECONDS
        async with self._status_lock:
            now = time.monotonic()
            if self._status is not None and now - self._status[0] < max_age:
                return self._status[1]
            checked_at = utcnow()
            try:
                status_sdk = self.sdk().with_options(timeout=STATUS_TIMEOUT_SECONDS)
                page = await status_sdk.models.list()
                result = Reachability(True, [m.id for m in page.data], None, checked_at)
            except AiUnavailable:
                raise
            except Exception as exc:
                result = Reachability(False, [], failure(exc).message, checked_at)
            self._status = (now, result)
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
        sdk = self.sdk()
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
                    yield chunk
        except Exception as exc:  # CancelledError is not an Exception: it passes through
            raise failure(exc) from exc

    async def complete_json(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        timeout_seconds: float,
        max_tokens: int = 300,
        caller: str = CALLER_ALERT,
    ) -> str:
        """One non-streamed completion constrained to a JSON schema; its text
        (the alert one-liners; an execution spec with ``caller=CALLER_SPEC``)."""
        # The SDK's own per-request timeout, not asyncio's: it closes the
        # HTTP request cleanly.
        sdk = self.sdk().with_options(timeout=timeout_seconds)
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
            )
        except Exception as exc:
            raise failure(exc) from exc
        if not response.choices or not response.choices[0].message.content:
            raise AiFailed("the model returned no text")
        return str(response.choices[0].message.content)

    async def complete_text(
        self, *, model: str, messages: list[dict[str, Any]], max_tokens: int = 800
    ) -> str:
        """One non-streamed plain-text completion (the chat summariser)."""
        try:
            response = await self.sdk().chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                max_tokens=max_tokens,
                user=CALLER_SUMMARY,
            )
        except Exception as exc:
            raise failure(exc) from exc
        if not response.choices or not response.choices[0].message.content:
            raise AiFailed("the model returned no text")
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
            response = await self.sdk().embeddings.create(
                model=model, input=[prefix + text for text in texts], user=caller
            )
        except Exception as exc:
            raise failure(exc) from exc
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
