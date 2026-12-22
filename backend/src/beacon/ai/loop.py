"""The tool loop: one chat turn, from the operator's message to the answer.

``run_turn`` is an *async generator*: it yields ``TurnEvent``s (a status, a
text delta, a tool call, ...) while it works; the worker's chat lane
(``ai/runner.py``) stores them for whoever watches. Per round it:

1. builds the history (within the token budget) and asks the model, streamed;
2. passes text deltas on as they arrive and collects the tool calls, whose
   arguments arrive in pieces;
3. if there were tool calls, runs each and appends its result, then goes
   round again; otherwise the turn is done.

Limits: 8 rounds, 3 proposals per turn. Every message is stored as soon as
it is complete, each in its own short transaction. An assistant message is
first stored as ``interrupted`` and updated while it streams, so a crash or
a Stop leaves it marked, never half-claimed as complete.

Waiting for the model: no chunk within 3 s shows "loading model" (a local
model being loaded); none within ``BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS`` is
"offline". The endpoint being down or answering 502/503/504 is "offline" at
once, and nothing is retried or sent to another model (ADR-033).
"""

import asyncio
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Unpack

from openai.types.chat import ChatCompletionChunk
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from beacon.ai import budget, fence, prompts, store, turns
from beacon.ai.client import AiClient, AiFailed, AiUnavailable
from beacon.ai.tools import read
from beacon.board.grants import MAX_TOOL_NAME
from beacon.config import Settings
from beacon.errors import DomainError
from beacon.models import ChatMessage
from beacon.text import one_line
from beacon.worker import jobs

log = logging.getLogger(__name__)

MAX_ROUNDS = 8
MAX_PROPOSALS = 3
# Module constants, so a test can shorten them.
LOADING_AFTER_SECONDS = 3.0
# How often a streaming answer is saved while it grows.
SAVE_EVERY_SECONDS = 1.0
# How often a wait checks whether the turn was stopped.
TICK_SECONDS = 0.25
PREVIEW_CHARS = 160
# The longest reason of a failure that is stored and shown (an endpoint's
# error may be a whole HTML page).
MAX_FAILURE_CHARS = 2_000
# What the model reads for a call whose result was never stored: the turn was
# cut off while the tool ran. Leaving the call out would hide an action that
# may have happened, and the model would ask for it again.
NO_RESULT = (
    '{"error": "no result was stored: the turn was cut off. The call may or may not have '
    'run; check before you repeat it"}'
)


def _tool_name(name: str) -> str:
    """A tool call's name, at most ``MAX_TOOL_NAME`` characters (the limit of
    tool names everywhere). The name is the model's output and nothing else
    bounds it; a longer one is no tool's, so it is cut with a marker that no
    tool name contains: the call then matches no tool and is refused, and the
    stored messages, the stream and the refusal never carry more than the cut."""
    return name if len(name) <= MAX_TOOL_NAME else name[: MAX_TOOL_NAME - 1] + "…"


@dataclass(frozen=True)
class TurnEvent:
    """One thing that happened in a turn: becomes ``event: kind`` + ``data``."""

    kind: str
    data: dict[str, Any]


class TurnCancelled(Exception):
    """The turn was stopped; end it and leave the answer interrupted."""


class _Loading:
    """Yielded by ``_timed`` when the first chunk is slow."""


LOADING = _Loading()


@dataclass
class TurnState:
    """What a turn knows while it runs, shared with the tool dispatch."""

    turn_id: str
    conversation_id: str
    model: str
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    ai: AiClient
    # Set by the chat lane to end the turn (``runner._Stop`` says why).
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    # Any tool in this turn returned fenced session text.
    read_untrusted: bool = False
    proposals: int = 0
    # The assistant message whose tool calls are being run.
    message_id: str | None = None


@dataclass
class _Call:
    id: str = ""
    name: str = ""
    arguments: str = ""


ActionResult = tuple[read.ToolOutput, list[TurnEvent]]
# Called with (state, call id, tool name, arguments) for a name that is not a
# read tool: the write actions plug in here (ai/executor.py). Returns None
# when the name is not an action either.
ActionDispatch = Callable[[TurnState, str, str, str], Awaitable[ActionResult | None]]
action_dispatch: ActionDispatch | None = None
action_schemas: Callable[[Settings], list[dict[str, Any]]] | None = None


def tool_schemas(settings: Settings) -> list[dict[str, Any]]:
    schemas = [tool.schema() for tool in read.offered(settings)]
    if action_schemas is not None:
        schemas += action_schemas(settings)
    return schemas


# --- history -------------------------------------------------------------------------


def _wire(rows: list[ChatMessage]) -> list[dict[str, Any]]:
    """Stored messages as the API wants them.

    ``action_result`` (Beacon's notice about a proposal) goes as a user
    message starting with "[Beacon]", which the system prompt explains. The
    API wants every tool call answered, so one without a stored result gets
    ``NO_RESULT``; an interrupted answer has no calls, only its text.
    """
    results = {r.tool_call_id: r for r in rows if r.role == "tool" and r.tool_call_id}
    out: list[dict[str, Any]] = []
    for row in rows:
        if row.role in ("user", "action_result"):
            out.append({"role": "user", "content": row.content or ""})
        elif row.role == "assistant":
            calls = row.tool_calls or []
            if calls and row.state == "complete":
                out.append(
                    {"role": "assistant", "content": row.content or None, "tool_calls": calls}
                )
                for call in calls:
                    result = results.get(call["id"])
                    out.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": NO_RESULT if result is None else result.content or "",
                        }
                    )
            elif row.content:
                out.append({"role": "assistant", "content": row.content})
    return out


async def build_messages(db: AsyncSession, state: TurnState) -> list[dict[str, Any]]:
    conversation = await store.get_conversation(db, state.conversation_id)
    rows = list(await store.messages(db, state.conversation_id))
    if conversation.summary and conversation.summary_upto_seq:
        rows = [r for r in rows if r.seq > conversation.summary_upto_seq]
    # Session text read in an earlier turn is still in the model's context,
    # and can still steer it: such a turn counts as having read it.
    if conversation.summary or any(r.untrusted for r in rows):
        state.read_untrusted = True
    system = prompts.ORCHESTRATOR
    if conversation.summary:
        system += f"\n\n{prompts.SUMMARY_NOTE}\n{fence.fence(conversation.summary, 'summary')}"
    head = [{"role": "system", "content": system}]
    tools = tool_schemas(state.settings)
    available = (
        state.settings.context_tokens_for(state.model)
        - budget.RESERVE_TOKENS
        - budget.estimate(json.dumps(tools), state.model)
        - budget.message_tokens(head[0], state.model)
    )
    kept, dropped = budget.fit(_wire(rows), available, state.model)
    if dropped:
        log.info("conversation %s: %d older messages left out", state.conversation_id, dropped)
        # Older messages no longer fit: have the worker fold them into the
        # conversation's summary (ai/summaries.py). One job per conversation
        # at a time (the dedupe key); the caller commits.
        await jobs.enqueue(
            db,
            "chat_summarize",
            {"conversation_id": state.conversation_id},
            dedupe_key=f"chat_summarize:{state.conversation_id}:{rows[-1].seq}",
        )
    return head + kept


# --- streaming with a clock ---------------------------------------------------------------


async def _timed(
    chunks: AsyncIterator[ChatCompletionChunk],
    cancel: asyncio.Event,
    first_token_timeout_seconds: float,
) -> AsyncIterator[ChatCompletionChunk | _Loading]:
    """``chunks``, plus ``LOADING`` once if the first is slow, AiFailed(offline)
    if it does not come in time, and TurnCancelled as soon as ``cancel`` is set.

    The next chunk is awaited in its own task, so waiting can be interrupted
    every tick to look at the clock, without cancelling the read itself.
    """
    started = time.monotonic()
    first = True
    told_loading = False
    try:
        while True:
            pending = asyncio.ensure_future(anext(chunks))
            try:
                while not pending.done():
                    await asyncio.wait({pending}, timeout=TICK_SECONDS)
                    if cancel.is_set():
                        raise TurnCancelled()
                    if first and not pending.done():
                        waited = time.monotonic() - started
                        if waited > first_token_timeout_seconds:
                            raise AiFailed(
                                f"no answer within {first_token_timeout_seconds:g} s",
                                offline=True,
                            )
                        if waited > LOADING_AFTER_SECONDS and not told_loading:
                            told_loading = True
                            yield LOADING
            except BaseException:
                pending.cancel()
                raise
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                return
            first = False
            yield chunk
    finally:
        # Close the HTTP stream whatever happened.
        aclose = getattr(chunks, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:  # an already broken stream
                log.debug("closing the model stream failed", exc_info=True)


# --- one turn ------------------------------------------------------------------------------


async def require_held(db: AsyncSession, turn: TurnState) -> None:
    """Every write of a turn goes through this, in the write's transaction.

    Raises:
        TurnCancelled: the turn was ended from outside (its worker had seemed
            dead), and another one may be running by now.
    """
    if not await turns.hold(db, turn.turn_id):
        raise TurnCancelled()


# `turn`, not `state`: a message has a `state` column, passed in **fields.
async def _save(turn: TurnState, message_id: str, **fields: Any) -> None:
    async with turn.session_factory() as db:
        await require_held(db, turn)
        row = await db.get(ChatMessage, message_id)
        if row is not None:
            for key, value in fields.items():
                setattr(row, key, value)
            await store.announce(db, turn.conversation_id, message_id)
            await db.commit()


async def _append(
    turn: TurnState, role: str, content: str | None, **fields: Unpack[store.MessageFields]
) -> ChatMessage:
    async with turn.session_factory() as db:
        message = await store.append_message(db, turn.conversation_id, role, content, **fields)
        # After the conversation's lock, the order archiving takes them in.
        await require_held(db, turn)
        await db.commit()
        return message


def _preview(text: str) -> str:
    text = one_line(text)
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1] + "…"


async def dispatch(state: TurnState, call: _Call) -> tuple[read.ToolOutput, list[TurnEvent]]:
    """Run one tool call: a read tool at once, a write action as a proposal."""
    tool = read.READ_TOOLS.get(call.name)
    if tool is not None and tool.enabled(state.settings):
        async with state.session_factory() as db:
            ctx = read.ToolContext(db=db, settings=state.settings, ai=state.ai)
            output = await read.run(ctx, tool, call.arguments)
            # Reads only, but end the transaction cleanly.
            await db.rollback()
        return output, []
    if action_dispatch is not None:
        handled = await action_dispatch(state, call.id, call.name, call.arguments)
        if handled is not None:
            output, events = handled
            return output, events
    names = ", ".join(sorted(t["function"]["name"] for t in tool_schemas(state.settings)))
    return read.refused(f"there is no tool {call.name!r}; the tools are: {names}"), []


@dataclass
class _Reply:
    """What the model has streamed so far in one round: its text, its tool
    calls (keyed by the index the pieces arrive with) and the token usage."""

    text: list[str] = field(default_factory=list)
    calls: dict[int, _Call] = field(default_factory=dict)
    usage: Any = None

    @property
    def content(self) -> str:
        return "".join(self.text)


async def run_turn(state: TurnState) -> AsyncIterator[TurnEvent]:
    """One turn: the model answers the conversation as it is stored (its last
    message is the operator's, or the notice of a decided proposal)."""
    yield TurnEvent("status", {"state": "thinking", "detail": None})

    for _round in range(MAX_ROUNDS):
        async with state.session_factory() as db:
            try:
                messages = await build_messages(db, state)
            except budget.OverBudget as exc:
                yield TurnEvent("error", {"kind": "budget", "detail": str(exc)})
                return
            # Only a summary job may have been queued; reads otherwise.
            await db.commit()
        # The server's prompt_tokens counts the tool schemas too, so the
        # estimate it calibrates against must count them as well.
        estimated = sum(budget.message_tokens(m, state.model) for m in messages) + budget.estimate(
            json.dumps(tool_schemas(state.settings)), state.model
        )
        answer = await _append(state, "assistant", "", model=state.model, state="interrupted")
        state.message_id = answer.message_id

        reply = _Reply()
        try:
            async for event in _stream_reply(state, messages, answer.message_id, reply):
                yield event
        except TurnCancelled:
            await _save(state, answer.message_id, content=reply.content, state="interrupted")
            return
        except (AiFailed, AiUnavailable) as exc:
            await _save(state, answer.message_id, content=reply.content, state="error")
            yield _failure_event(exc)
            return

        calls = _ordered_calls(reply.calls)
        await _save_complete(state, answer.message_id, reply, calls, estimated)
        if not calls:
            yield _done_event(state.model, answer.message_id, reply.usage)
            return

        async for event in _run_calls(state, calls):
            yield event
        if state.cancel.is_set():
            return

    yield TurnEvent(
        "error",
        {"kind": "loop_limit", "detail": f"stopped after {MAX_ROUNDS} rounds of tool calls"},
    )


async def _stream_reply(
    state: TurnState, messages: list[dict[str, Any]], message_id: str, reply: _Reply
) -> AsyncIterator[TurnEvent]:
    """Ask the model and stream its answer into ``reply``, yielding a status
    while the model loads and each text delta as it arrives. The growing text
    is saved every ``SAVE_EVERY_SECONDS``. TurnCancelled, AiFailed and
    AiUnavailable reach the caller, which still has the text in ``reply``."""
    last_save = time.monotonic()
    stream = state.ai.stream_chat(
        model=state.model,
        messages=messages,
        tools=tool_schemas(state.settings),
        max_tokens=budget.RESERVE_TOKENS,
    )
    silence = state.settings.ai_first_token_timeout_seconds
    async for item in _timed(stream, state.cancel, silence):
        if isinstance(item, _Loading):
            yield TurnEvent("status", {"state": "loading_model", "detail": "the model is loading"})
            continue
        for text in _absorb(reply, item):
            yield TurnEvent("delta", {"text": text})
        if time.monotonic() - last_save > SAVE_EVERY_SECONDS:
            last_save = time.monotonic()
            await _save(state, message_id, content=reply.content)


def _clean(text: str | None) -> str:
    """Text from the endpoint without what Postgres refuses to store: NUL, and
    half of a surrogate pair (a character cut in two), which becomes ``?``."""
    return (text or "").replace("\x00", "").encode("utf-8", "replace").decode()


def _absorb(reply: _Reply, chunk: ChatCompletionChunk) -> Iterator[str]:
    """Add one streamed chunk to ``reply``, yielding each new piece of text.
    A tool call arrives in pieces: its id and name once, its arguments in parts."""
    if chunk.usage is not None:
        reply.usage = chunk.usage
    for choice in chunk.choices:
        delta = choice.delta
        if content := _clean(delta.content):
            reply.text.append(content)
            yield content
        for piece in delta.tool_calls or []:
            call = reply.calls.setdefault(piece.index, _Call())
            call.id = piece.id or call.id
            if piece.function is not None:
                call.name = _tool_name(_clean(piece.function.name) or call.name)
                call.arguments += _clean(piece.function.arguments)


def _failure_event(exc: AiFailed | AiUnavailable) -> TurnEvent:
    """The event that tells the operator why the model gave no answer."""
    if isinstance(exc, AiUnavailable):
        return TurnEvent("status", {"state": "unconfigured", "detail": str(exc)})
    detail = _clean(exc.message)[:MAX_FAILURE_CHARS]
    if exc.offline:
        return TurnEvent("status", {"state": "offline", "detail": detail})
    return TurnEvent("error", {"kind": "ai_failed", "detail": detail})


def _ordered_calls(calls: dict[int, _Call]) -> list[_Call]:
    """The tool calls in the order the model made them, each with an id."""
    ordered = [calls[i] for i in sorted(calls)]
    for call in ordered:
        # Some local servers leave the id out; the API needs one to match
        # each result to its call.
        call.id = call.id or f"call_{secrets.token_hex(6)}"
    return ordered


async def _save_complete(
    state: TurnState, message_id: str, reply: _Reply, calls: list[_Call], estimated: int
) -> None:
    """Store the finished answer with its tool calls and token counts, after
    teaching the token estimate the prompt size the server reported."""
    wire_calls = [
        {
            "id": c.id,
            "type": "function",
            "function": {"name": c.name, "arguments": c.arguments},
        }
        for c in calls
    ]
    prompt_tokens = getattr(reply.usage, "prompt_tokens", None)
    budget.calibrate(state.model, estimated, prompt_tokens)
    await _save(
        state,
        message_id,
        content=reply.content,
        tool_calls=wire_calls or None,
        state="complete",
        prompt_tokens=prompt_tokens,
        completion_tokens=getattr(reply.usage, "completion_tokens", None),
    )


def _done_event(model: str, message_id: str, usage: Any) -> TurnEvent:
    """The last event of a turn that ended with an answer, not a tool call."""
    return TurnEvent(
        "done",
        {
            "message_id": message_id,
            "model": model,
            "usage": {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
            },
        },
    )


async def _run_calls(state: TurnState, calls: list[_Call]) -> AsyncIterator[TurnEvent]:
    """Run the tool calls one by one, storing each result and yielding the
    call, its result and whatever events the tool adds. Once the turn is
    stopped, the calls not run yet are stored as refused."""
    for call in calls:
        if state.cancel.is_set():
            await _skip_call(state, call)
            continue
        yield TurnEvent(
            "tool_call",
            {"id": call.id, "name": call.name, "args_preview": _preview(call.arguments)},
        )
        try:
            output, events = await dispatch(state, call)
        except DomainError as exc:
            output, events = read.refused(exc.message, code=exc.code), []
        result = await _store_result(state, call, output)
        yield result
        for event in events:
            yield event


async def _skip_call(state: TurnState, call: _Call) -> None:
    """Store a refusal for a call that was not run: every call needs a
    result, or the history would hold calls without answers."""
    skipped = read.refused("not run: the turn was stopped")
    await _append(
        state,
        "tool",
        skipped.content,
        tool_call_id=call.id,
        tool_name=call.name,
        preview=skipped.preview,
        tool_ok=skipped.ok,
    )


async def _store_result(state: TurnState, call: _Call, output: read.ToolOutput) -> TurnEvent:
    """Store a tool's result as a message; returns the ``tool_result`` event."""
    if output.untrusted:
        state.read_untrusted = True
    # Stored and streamed alike, so a reload shows the same line.
    # One line, clipped: refusals quote error messages of any length.
    preview = _preview(output.preview)
    await _append(
        state,
        "tool",
        output.content,
        tool_call_id=call.id,
        tool_name=call.name,
        untrusted=output.untrusted,
        preview=preview,
        tool_ok=output.ok,
    )
    return TurnEvent(
        "tool_result",
        {"id": call.id, "name": call.name, "ok": output.ok, "preview": preview},
    )
