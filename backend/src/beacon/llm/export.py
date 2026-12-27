"""Beacon's own OpenRouter calls, sent to Phoenix as spans.

Beacon's requests to OpenRouter pass no model proxy, so no proxy traces them.
With ``BEACON_PHOENIX_EXPORT_OPENROUTER`` on, ``AiClient`` records each one in
a ``Recording`` and ``SpanExporter`` posts it as one OpenInference ``LLM``
span to Phoenix's REST API (``POST /v1/projects/{project}/spans``, body
``{data: [span]}``, ``202``; flat attribute names, which Phoenix unflattens;
the project is created with its first span). The attributes are the ones
``spans.py`` reads, so the calls appear in Audit -> LLM calls like a proxy's.

**Masked before it leaves.** Every message text, tool call, answer and error
goes through the hook events' scanner (``redact_text``) before the span is
built, so, unlike a proxy's spans, Phoenix never holds the original. A text is
cut at ``EXPORT_TEXT_CHARS``; the span says how much of it is missing
(``metadata.text_cut_chars``).

**One trace per piece of work.** A call made inside ``tracing(trace)`` joins
that ``Trace``; ``SpanExporter.end`` then sends the span the calls hang from.
A trace's ids come from its key alone. A call outside any trace is its own. A
review's run is a trace without calls: its model is asked on the operator's
machine, and Beacon only knows how it ended.

**Never in the way of the call.** A span is built and posted in a background
task after the call has ended: masking runs in a worker thread, a failure is
one log line (the cause in our words, never the body or the key) and is never
raised. At most ``MAX_PENDING`` posts are in flight; more are dropped, and
the log counts them. ``close()`` gives the pending ones a moment to finish.

**Off unless configured** (``Settings.phoenix_export_enabled``): no exporter
exists, and nothing is recorded.
"""

import asyncio
import hashlib
import json
import logging
import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

import httpx2
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from openai.types.completion_usage import CompletionUsage

from beacon.clock import utcnow
from beacon.config import Settings
from beacon.ingest.redaction import redact_text
from beacon.llm.phoenix import failure, project_path, refusal
from beacon.llm.spans import amount

log = logging.getLogger(__name__)

# Tests point this at the in-process fake Phoenix; None means real HTTP.
transport: httpx2.AsyncBaseTransport | None = None

REQUEST_TIMEOUT_SECONDS: Final = 10.0
# How long ``close()`` waits for the posts still in flight.
CLOSE_TIMEOUT_SECONDS: Final = 5.0
MAX_PENDING: Final = 32
# One message, answer or tool argument list; a prompt is mostly history.
EXPORT_TEXT_CHARS: Final = 32_000
# A model name, a role, a tool's name.
EXPORT_FIELD_CHARS: Final = 200
PROVIDER: Final = "openrouter"
# The finish reason of an answer that stopped at ``max_tokens``.
CUT_OFF: Final = "length"

type Metadata = Mapping[str, str | int | float | None]


@dataclass(frozen=True, slots=True)
class Trace:
    """One piece of work whose calls belong together, such as a review run."""

    name: str
    trace_id: str
    # The span the calls hang from.
    span_id: str
    # Groups the traces about one subject (every review of a pull request).
    session: str
    # What Phoenix filters by (``metadata["repo"] == "..."``).
    metadata: Metadata

    @classmethod
    def of(cls, key: str, *, name: str, session: str, metadata: Metadata) -> "Trace":
        """The trace of ``key``: the same ids for the same key, in any process."""
        digest = hashlib.sha256(key.encode()).hexdigest()
        return cls(name, digest[:32], digest[32:48], session, metadata)


_current: ContextVar[Trace | None] = ContextVar("beacon_llm_trace", default=None)


@contextmanager
def tracing(trace: Trace) -> Iterator[None]:
    """The calls made inside belong to ``trace``."""
    token = _current.set(trace)
    try:
        yield
    finally:
        _current.reset(token)


@dataclass(slots=True)
class Recording:
    """One model call as it happens: the request, then what came back."""

    model: str
    caller: str
    # The request's messages (a copy of the list; the dicts are not changed).
    messages: list[dict[str, Any]]
    # What else the request asked for (max_tokens, the tool names, ...).
    invocation: dict[str, Any]
    started_at: datetime = field(default_factory=utcnow)
    trace: Trace | None = field(default_factory=_current.get)
    text: list[str] = field(default_factory=list)
    # The model's thinking, when OpenRouter passes it on.
    reasoning: list[str] = field(default_factory=list)
    # Tool calls of the answer by index: [name, arguments], each built from deltas.
    tool_calls: dict[int, list[str]] = field(default_factory=dict)
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    # Parts of the two counts above: thinking, and prompt read from a cache.
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    # Who answered: OpenRouter routes a model to one of many providers.
    upstream_provider: str | None = None
    response_model: str | None = None
    generation_id: str | None = None
    # What OpenRouter charged for the call (its ``usage.cost``: credits are dollars).
    cost_usd: float | None = None

    def add_chunk(self, chunk: ChatCompletionChunk) -> None:
        """One streamed chunk (its first choice; Beacon asks for one)."""
        self._answered_by(chunk)
        if chunk.usage is not None:
            self._usage(chunk.usage)
        for choice in chunk.choices:
            if choice.index != 0:
                continue
            if choice.delta.content:
                self.text.append(choice.delta.content)
            self._thought(choice.delta.model_extra)
            for call in choice.delta.tool_calls or []:
                slot = self.tool_calls.setdefault(call.index, ["", ""])
                if call.function is not None:
                    slot[0] += call.function.name or ""
                    slot[1] += call.function.arguments or ""
            if choice.finish_reason:
                self.finish_reason = choice.finish_reason

    def add_completion(self, response: ChatCompletion) -> None:
        """A whole (non-streamed) answer."""
        self._answered_by(response)
        if response.usage is not None:
            self._usage(response.usage)
        if not response.choices:
            return
        choice = response.choices[0]
        self.finish_reason = choice.finish_reason
        if choice.message.content:
            self.text.append(choice.message.content)
        self._thought(choice.message.model_extra)
        for index, call in enumerate(choice.message.tool_calls or []):
            function = getattr(call, "function", None)
            if function is not None:
                self.tool_calls[index] = [function.name, function.arguments]

    # ``provider`` and ``reasoning`` are OpenRouter's own fields, so the SDK
    # keeps them among the extras.
    def _answered_by(self, answer: ChatCompletion | ChatCompletionChunk) -> None:
        self.generation_id = answer.id or self.generation_id
        self.response_model = answer.model or self.response_model
        provider = (answer.model_extra or {}).get("provider")
        if isinstance(provider, str) and provider:
            self.upstream_provider = provider

    def _thought(self, extra: dict[str, Any] | None) -> None:
        reasoning = (extra or {}).get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            self.reasoning.append(reasoning)

    def _usage(self, usage: CompletionUsage) -> None:
        self.prompt_tokens = usage.prompt_tokens
        self.completion_tokens = usage.completion_tokens
        self.total_tokens = usage.total_tokens
        if usage.completion_tokens_details is not None:
            self.reasoning_tokens = usage.completion_tokens_details.reasoning_tokens
        if usage.prompt_tokens_details is not None:
            self.cached_tokens = usage.prompt_tokens_details.cached_tokens
        # Not in the OpenAI schema, so the SDK keeps it among the extras.
        self.cost_usd = amount((usage.model_extra or {}).get("cost"))


@dataclass(frozen=True, slots=True)
class Outcome:
    """How a recorded call ended."""

    ended_at: datetime
    # The sentence the caller got (AiFailed.message: the key already scrubbed).
    error: str | None = None
    # The consumer stopped reading before the answer was complete.
    cancelled: bool = False


def build_span(recording: Recording, outcome: Outcome) -> dict[str, Any]:
    """The Phoenix span of one call, every text masked (pure, CPU only)."""
    attrs: dict[str, Any] = {
        "llm.model_name": _field(recording.model),
        "llm.provider": PROVIDER,
        "llm.invocation_parameters": json.dumps(recording.invocation, default=str),
        "user.id": _field(recording.caller),
    }
    for index, message in enumerate(recording.messages):
        attrs |= _message_attrs(f"llm.input_messages.{index}.message", message)
    whole_answer, whole_reasoning = "".join(recording.text), "".join(recording.reasoning)
    answer, reasoning = _text(whole_answer), _text(whole_reasoning)
    if answer or reasoning or recording.tool_calls or recording.finish_reason:
        prefix = "llm.output_messages.0.message"
        attrs[f"{prefix}.role"] = "assistant"
        if answer:
            attrs[f"{prefix}.content"] = answer
            attrs |= {"output.value": answer, "output.mime_type": "text/plain"}
        if reasoning:
            part = f"{prefix}.contents.0.message_content"
            attrs |= {f"{part}.type": "reasoning", f"{part}.text": reasoning}
        for position, (_, (name, arguments)) in enumerate(sorted(recording.tool_calls.items())):
            attrs |= _tool_call_attrs(f"{prefix}.tool_calls.{position}", name, arguments)
    if recording.finish_reason:
        attrs["llm.finish_reason"] = _field(recording.finish_reason)
    for name, count in (
        ("prompt", recording.prompt_tokens),
        ("completion", recording.completion_tokens),
        ("total", recording.total_tokens),
        ("completion_details.reasoning", recording.reasoning_tokens),
        ("prompt_details.cache_read", recording.cached_tokens),
    ):
        if count is not None:
            attrs[f"llm.token_count.{name}"] = count
    if recording.cost_usd is not None:
        attrs["llm.cost.total"] = recording.cost_usd
    if recording.response_model:
        attrs["llm.response.model_name"] = _field(recording.response_model)
    trace = recording.trace
    if trace is not None:
        attrs["session.id"] = _field(trace.session)
    texts = [_content(message.get("content")) for message in recording.messages]
    missing = sum(
        max(0, len(text) - EXPORT_TEXT_CHARS) for text in (*texts, whole_answer, whole_reasoning)
    )
    attrs |= _metadata_attrs(
        {
            **(trace.metadata if trace is not None else {}),
            "upstream_provider": recording.upstream_provider,
            "generation_id": recording.generation_id,
            "system_prompt_sha": _system_prompt_sha(recording.messages),
            # Phoenix has a shortened prompt or answer; the model had it whole.
            "text_cut_chars": missing or None,
        }
    )
    if outcome.error is not None:
        status, status_message = "ERROR", _field(outcome.error)
    elif outcome.cancelled:
        # Not a failure (the reader stopped, e.g. the chat's Stop), not a whole answer either.
        status, status_message = "UNSET", "cancelled before the answer was complete"
    elif recording.finish_reason == CUT_OFF:
        # Nothing went wrong on the wire, but the answer has no end.
        status, status_message = "ERROR", "the answer was cut off at max_tokens"
    else:
        status, status_message = "OK", ""
    return {
        "name": f"chat {_field(recording.model)}",
        "context": {
            "trace_id": secrets.token_hex(16) if trace is None else trace.trace_id,
            "span_id": secrets.token_hex(8),
        },
        "span_kind": "LLM",
        "parent_id": None if trace is None else trace.span_id,
        "start_time": recording.started_at.isoformat(),
        "end_time": outcome.ended_at.isoformat(),
        "status_code": status,
        "status_message": status_message,
        "attributes": attrs,
        "events": [],
    }


@dataclass(frozen=True, slots=True)
class Ending:
    """How a trace's piece of work ended."""

    started_at: datetime
    ended_at: datetime
    # What came of it, in words.
    output: str = ""
    error: str | None = None
    # Added to the trace's own (a verdict, counts).
    metadata: Metadata = field(default_factory=dict)


def build_trace_span(trace: Trace, ending: Ending) -> dict[str, Any]:
    """The span a trace's calls hang from, masked like theirs."""
    attrs: dict[str, Any] = {"session.id": _field(trace.session), "input.value": _field(trace.name)}
    output = _text(ending.output)
    if output:
        attrs |= {"output.value": output, "output.mime_type": "text/plain"}
    attrs |= _metadata_attrs({**trace.metadata, **ending.metadata})
    return {
        "name": _field(trace.name),
        "context": {"trace_id": trace.trace_id, "span_id": trace.span_id},
        "span_kind": "CHAIN",
        "parent_id": None,
        "start_time": ending.started_at.isoformat(),
        "end_time": ending.ended_at.isoformat(),
        "status_code": "OK" if ending.error is None else "ERROR",
        "status_message": "" if ending.error is None else _field(ending.error),
        "attributes": attrs,
        "events": [],
    }


def _metadata_attrs(metadata: Metadata) -> dict[str, Any]:
    return {
        f"metadata.{name}": _field(value) if isinstance(value, str) else value
        for name, value in metadata.items()
        if value is not None
    }


def _system_prompt_sha(messages: list[dict[str, Any]]) -> str | None:
    """Tells two versions of a prompt apart: the instructions are the system
    message, what they are applied to is the rest."""
    for message in messages:
        if message.get("role") == "system":
            text = _content(message.get("content"))
            return hashlib.sha256(text.encode()).hexdigest()[:12]
    return None


def _text(value: str) -> str:
    return redact_text(value, EXPORT_TEXT_CHARS) if value else ""


def _field(value: str) -> str:
    return redact_text(value, EXPORT_FIELD_CHARS)


def _content(content: object) -> str:
    """A request message's content as text: a string or a list of typed parts."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    lines = []
    for part in content:
        if isinstance(part, dict):
            text = part.get("text")
            lines.append(text if isinstance(text, str) else f"[{part.get('type', 'part')}]")
    return "\n".join(lines)


def _message_attrs(prefix: str, message: dict[str, Any]) -> dict[str, Any]:
    attrs: dict[str, Any] = {f"{prefix}.role": _field(str(message.get("role") or "unknown"))}
    content = _text(_content(message.get("content")))
    if content:
        attrs[f"{prefix}.content"] = content
    call_id = message.get("tool_call_id")
    if isinstance(call_id, str):
        attrs[f"{prefix}.tool_call_id"] = _field(call_id)
    for position, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") if isinstance(call, dict) else None
        if isinstance(function, dict):
            arguments = function.get("arguments")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments, default=str)
            name = function.get("name")
            attrs |= _tool_call_attrs(
                f"{prefix}.tool_calls.{position}", name if isinstance(name, str) else "?", arguments
            )
    return attrs


def _tool_call_attrs(prefix: str, name: str, arguments: str) -> dict[str, Any]:
    return {
        f"{prefix}.tool_call.function.name": _field(name or "?"),
        f"{prefix}.tool_call.function.arguments": _text(arguments),
    }


class SpanExporter:
    """One per ``AiClient``. Each post uses a short-lived HTTP client, as
    ``PhoenixClient`` does: a call to OpenRouter is a rare event."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pending: set[asyncio.Task[None]] = set()
        self._dropped = 0

    def send(self, recording: Recording, outcome: Outcome) -> None:
        """Post the call's span in the background; never raises, never waits."""
        self._queue(lambda: build_span(recording, outcome))

    def end(self, trace: Trace, ending: Ending) -> None:
        """Post the span the trace's calls hang from, in the same way."""
        self._queue(lambda: build_trace_span(trace, ending))

    def _queue(self, build: Callable[[], dict[str, Any]]) -> None:
        if len(self._pending) >= MAX_PENDING:
            self._dropped += 1
            log.warning(
                "tracing server is behind: an OpenRouter call was not exported (%d so far)",
                self._dropped,
            )
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # A stream closed by the garbage collector after its loop ended.
            return
        task = loop.create_task(self._export(build))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _export(self, build: Callable[[], dict[str, Any]]) -> None:
        try:
            # Masking a long prompt takes a while: not on the event loop.
            await self._post(await asyncio.to_thread(build))
        except Exception:
            # A bug here must not surface anywhere else: the call has answered.
            log.exception("could not export an OpenRouter call to the tracing server")

    async def _post(self, span: dict[str, Any]) -> None:
        base = self.settings.phoenix_url
        if base is None:
            return
        headers = {"Accept": "application/json"}
        key = self.settings.phoenix_export_api_key
        if key is not None:
            headers["Authorization"] = f"Bearer {key.get_secret_value()}"
        url = f"{base}{project_path(self.settings.phoenix_project)}/spans"
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                async with httpx2.AsyncClient(
                    transport=transport, timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False
                ) as client:
                    response = await client.post(url, json={"data": [span]}, headers=headers)
        except (httpx2.HTTPError, httpx2.InvalidURL, TimeoutError) as exc:
            log.warning("OpenRouter call not exported: %s", failure(exc).reason)
            return
        if not response.is_success:
            log.warning("OpenRouter call not exported: %s", refusal(response.status_code).reason)

    async def close(self) -> None:
        """Wait a moment for the posts in flight; cancel what is left."""
        pending = set(self._pending)
        if not pending:
            return
        _, late = await asyncio.wait(pending, timeout=CLOSE_TIMEOUT_SECONDS)
        for task in late:
            task.cancel()
        if late:
            log.warning("%d OpenRouter calls were not exported before shutdown", len(late))
