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
cut at ``EXPORT_TEXT_CHARS``.

**Never in the way of the call.** A span is built and posted in a background
task after the call has ended: masking runs in a worker thread, a failure is
one log line (the cause in our words, never the body or the key) and is never
raised. At most ``MAX_PENDING`` posts are in flight; more are dropped, and
the log counts them. ``close()`` gives the pending ones a moment to finish.

**Off unless configured** (``Settings.phoenix_export_enabled``): no exporter
exists, and nothing is recorded.
"""

import asyncio
import json
import logging
import secrets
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
    text: list[str] = field(default_factory=list)
    # Tool calls of the answer by index: [name, arguments], each built from deltas.
    tool_calls: dict[int, list[str]] = field(default_factory=dict)
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    # What OpenRouter charged for the call (its ``usage.cost``: credits are dollars).
    cost_usd: float | None = None

    def add_chunk(self, chunk: ChatCompletionChunk) -> None:
        """One streamed chunk (its first choice; Beacon asks for one)."""
        if chunk.usage is not None:
            self._usage(chunk.usage)
        for choice in chunk.choices:
            if choice.index != 0:
                continue
            if choice.delta.content:
                self.text.append(choice.delta.content)
            for call in choice.delta.tool_calls or []:
                slot = self.tool_calls.setdefault(call.index, ["", ""])
                if call.function is not None:
                    slot[0] += call.function.name or ""
                    slot[1] += call.function.arguments or ""
            if choice.finish_reason:
                self.finish_reason = choice.finish_reason

    def add_completion(self, response: ChatCompletion) -> None:
        """A whole (non-streamed) answer."""
        if response.usage is not None:
            self._usage(response.usage)
        if not response.choices:
            return
        choice = response.choices[0]
        self.finish_reason = choice.finish_reason
        if choice.message.content:
            self.text.append(choice.message.content)
        for index, call in enumerate(choice.message.tool_calls or []):
            function = getattr(call, "function", None)
            if function is not None:
                self.tool_calls[index] = [function.name, function.arguments]

    def _usage(self, usage: CompletionUsage) -> None:
        self.prompt_tokens = usage.prompt_tokens
        self.completion_tokens = usage.completion_tokens
        self.total_tokens = usage.total_tokens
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
    answer = _text("".join(recording.text))
    if answer or recording.tool_calls or recording.finish_reason:
        prefix = "llm.output_messages.0.message"
        attrs[f"{prefix}.role"] = "assistant"
        if answer:
            attrs[f"{prefix}.content"] = answer
            attrs |= {"output.value": answer, "output.mime_type": "text/plain"}
        for position, (_, (name, arguments)) in enumerate(sorted(recording.tool_calls.items())):
            attrs |= _tool_call_attrs(f"{prefix}.tool_calls.{position}", name, arguments)
    if recording.finish_reason:
        attrs["llm.finish_reason"] = _field(recording.finish_reason)
    for name, count in (
        ("prompt", recording.prompt_tokens),
        ("completion", recording.completion_tokens),
        ("total", recording.total_tokens),
    ):
        if count is not None:
            attrs[f"llm.token_count.{name}"] = count
    if recording.cost_usd is not None:
        attrs["llm.cost.total"] = recording.cost_usd
    if outcome.error is not None:
        status, status_message = "ERROR", _field(outcome.error)
    elif outcome.cancelled:
        # Not a failure (the reader stopped, e.g. the chat's Stop), not a whole answer either.
        status, status_message = "UNSET", "cancelled before the answer was complete"
    else:
        status, status_message = "OK", ""
    return {
        "name": f"chat {_field(recording.model)}",
        "context": {"trace_id": secrets.token_hex(16), "span_id": secrets.token_hex(8)},
        "span_kind": "LLM",
        "parent_id": None,
        "start_time": recording.started_at.isoformat(),
        "end_time": outcome.ended_at.isoformat(),
        "status_code": status,
        "status_message": status_message,
        "attributes": attrs,
        "events": [],
    }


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
        task = loop.create_task(self._export(recording, outcome))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _export(self, recording: Recording, outcome: Outcome) -> None:
        try:
            # Masking a long prompt takes a while: not on the event loop.
            span = await asyncio.to_thread(build_span, recording, outcome)
            await self._post(span)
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
