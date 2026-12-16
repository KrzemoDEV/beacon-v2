"""Totals over the LLM calls of a time window (``GET /api/llm/summary``).

Phoenix's REST API filters spans but cannot aggregate them, so
``SummaryCache`` reads the window's calls page by page (through
``PhoenixClient.calls_page``) and ``summarise`` counts them. Every call is
read with ``spans.parse_call``, the same reader as the list, so the numbers
match what the list shows. No prompt or answer text is part of a summary:
only counts, durations, model names (masked like the list's) and the id of
the largest call.

``summarise`` is pure (no I/O), so it is tested with plain ``Call`` values.
"""

import asyncio
import math
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal, Protocol

from beacon.clock import utcnow
from beacon.llm.masking import mask_field
from beacon.llm.spans import Call

SummaryWindow = Literal["1h", "24h", "7d"]
WINDOWS: Final[dict[SummaryWindow, timedelta]] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
# The scan reads pages of this many calls, at most SUMMARY_MAX_CALLS of them
# and for about SUMMARY_DEADLINE_SECONDS; beyond either the summary says
# ``complete: false``. A summary is reused for a minute.
SUMMARY_PAGE_SIZE = 100
SUMMARY_MAX_CALLS = 5_000
SUMMARY_DEADLINE_SECONDS = 30.0
SUMMARY_CACHE_SECONDS = 60.0


class CallPages(Protocol):
    """What the scan needs from the Phoenix client (``PhoenixClient``)."""

    async def calls_page(
        self, *, limit: int, since: datetime, until: datetime, cursor: str | None
    ) -> tuple[list[Call], str | None]: ...


@dataclass(frozen=True, slots=True)
class CallCounts:
    total: int
    ok: int
    error: int
    unknown: int


@dataclass(frozen=True, slots=True)
class ModelErrors:
    model: str | None
    errors: int
    calls: int


@dataclass(frozen=True, slots=True)
class LargestCall:
    span_id: str
    total_tokens: int


@dataclass(frozen=True, slots=True)
class Tokens:
    prompt: int
    completion: int
    total: int
    # Calls that recorded no token count at all (not counted above).
    calls_without_counts: int
    largest: LargestCall | None


@dataclass(frozen=True, slots=True)
class ModelDuration:
    model: str | None
    calls: int
    p50_ms: int | None
    p95_ms: int | None


@dataclass(frozen=True, slots=True)
class Durations:
    p50_ms: int | None
    p95_ms: int | None
    by_model: list[ModelDuration]


@dataclass(frozen=True, slots=True)
class Summary:
    since: datetime
    until: datetime
    computed_at: datetime
    # False when the scan stopped before the start of the window (too many
    # calls, or the server was too slow): the numbers cover the newest calls.
    complete: bool
    calls: CallCounts
    errors_by_model: list[ModelErrors]
    tokens: Tokens
    duration: Durations


def percentile(sorted_values: list[int], fraction: float) -> int | None:
    """The nearest-rank percentile: the smallest value with at least
    ``fraction`` of the values at or below it (always a real value)."""
    if not sorted_values:
        return None
    rank = math.ceil(fraction * len(sorted_values))
    return sorted_values[max(rank, 1) - 1]


def _call_tokens(call: Call) -> int | None:
    """The call's total, or prompt + completion when only those were recorded."""
    if call.total_tokens is not None:
        return call.total_tokens
    if call.prompt_tokens is None and call.completion_tokens is None:
        return None
    return (call.prompt_tokens or 0) + (call.completion_tokens or 0)


def _tokens(calls: list[Call]) -> Tokens:
    largest: LargestCall | None = None
    total = without = 0
    for call in calls:
        tokens = _call_tokens(call)
        if tokens is None:
            without += 1
            continue
        total += tokens
        if largest is None or tokens > largest.total_tokens:
            largest = LargestCall(call.span_id, tokens)
    return Tokens(
        prompt=sum(call.prompt_tokens or 0 for call in calls),
        completion=sum(call.completion_tokens or 0 for call in calls),
        total=total,
        calls_without_counts=without,
        largest=largest,
    )


def _durations(calls: list[Call]) -> tuple[int | None, int | None]:
    values = sorted(call.duration_ms for call in calls if call.duration_ms is not None)
    return percentile(values, 0.5), percentile(values, 0.95)


def summarise(
    calls: list[Call], *, since: datetime, until: datetime, computed_at: datetime, complete: bool
) -> Summary:
    """The totals of ``calls`` (already limited to the window)."""
    by_model: dict[str | None, list[Call]] = defaultdict(list)
    for call in calls:
        by_model[call.model].append(call)
    # Model names are masked like the list's (a client chose them); the
    # masking is done once per name, not once per call.
    names = {model: mask_field(model) for model in by_model}

    errors = [
        ModelErrors(names[model], errors, len(group))
        for model, group in by_model.items()
        if (errors := sum(call.status == "error" for call in group))
    ]
    errors.sort(key=lambda entry: (-entry.errors, entry.model or ""))

    per_model = [
        ModelDuration(names[model], len(group), *_durations(group))
        for model, group in by_model.items()
    ]
    per_model.sort(key=lambda entry: (-entry.calls, entry.model or ""))

    return Summary(
        since=since,
        until=until,
        computed_at=computed_at,
        complete=complete,
        calls=CallCounts(
            total=len(calls),
            ok=sum(call.status == "ok" for call in calls),
            error=sum(call.status == "error" for call in calls),
            unknown=sum(call.status == "unknown" for call in calls),
        ),
        errors_by_model=errors,
        tokens=_tokens(calls),
        duration=Durations(*_durations(calls), by_model=per_model),
    )


class SummaryCache:
    """One summary per window, reused for SUMMARY_CACHE_SECONDS, so a panel
    tab left open does not rescan every few seconds. Each window has its own
    lock: requests for a window wait for its scan in progress and take its
    answer, and a long week scan never holds up the hour."""

    def __init__(self, pages: CallPages) -> None:
        self._pages = pages
        self._cached: dict[SummaryWindow, tuple[float, Summary]] = {}
        self._locks = {window: asyncio.Lock() for window in WINDOWS}

    async def get(self, window: SummaryWindow) -> Summary:
        """The window's summary; a failed request (PhoenixError) propagates."""
        async with self._locks[window]:
            cached = self._cached.get(window)
            if cached is not None and time.monotonic() - cached[0] < SUMMARY_CACHE_SECONDS:
                return cached[1]
            started = time.monotonic()
            until = utcnow()
            since = until - WINDOWS[window]
            calls, complete = await self._scan(since, until)
            result = summarise(
                calls, since=since, until=until, computed_at=utcnow(), complete=complete
            )
            self._cached[window] = (started, result)
            return result

    async def _scan(self, since: datetime, until: datetime) -> tuple[list[Call], bool]:
        """The calls started in ``[since, until)``, newest first, and whether
        that is all of them (False when the scan stopped at the call cap or
        the deadline)."""
        deadline = time.monotonic() + SUMMARY_DEADLINE_SECONDS
        found: list[Call] = []
        cursor: str | None = None
        while True:
            calls, cursor = await self._pages.calls_page(
                limit=SUMMARY_PAGE_SIZE, since=since, until=until, cursor=cursor
            )
            # Trust the server's time filter only as far as the answer says.
            found.extend(call for call in calls if since <= call.started_at < until)
            if len(found) >= SUMMARY_MAX_CALLS:
                complete = len(found) == SUMMARY_MAX_CALLS and not await self._more(
                    since, until, cursor
                )
                return found[:SUMMARY_MAX_CALLS], complete
            # The newest come first: a call older than the window ends it,
            # even from a server that ignored ``start_time``.
            if cursor is None or (calls and calls[-1].started_at < since):
                return found, True
            if time.monotonic() > deadline:
                return found, False

    async def _more(self, since: datetime, until: datetime, cursor: str | None) -> bool:
        """Whether the window holds a call after the page ``cursor`` points
        past: one call is asked for, so a window of exactly the cap is
        complete."""
        if cursor is None:
            return False
        calls, _ = await self._pages.calls_page(limit=1, since=since, until=until, cursor=cursor)
        return any(since <= call.started_at < until for call in calls)
