"""The review model's answers: parsed defensively, every comment checked (pure).

**The answer is untrusted.** Models wrap JSON in code fences, prose and
thinking, so the object is looked for in the text; some end it without its
last closing brackets, which are added. A comment survives only
when it sits on a line GitHub would accept (a line of a diff the model was
shown, ``domain/diffs.py``: GitHub refuses a whole review over one bad line)
and when it quotes, word for word, a line of code the model was shown
(``Evidence``). The second rule is what tells a finding from a guess: a
model that says a name is not imported has to quote the import block, and it
cannot quote a line that is not there.

The check is mechanical, not semantic: a false claim that quotes a real
line survives it. It removes the claims about code the model never read,
which were the false ones in practice. Counts and lengths are capped.
"""

import json
import re
from collections.abc import Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from beacon.domain.diffs import commentable
from beacon.domain.reviews import MAX_FINDING_TITLE, CommentSide, Verdict
from beacon.github.client import ReviewCommentIn
from beacon.review_model.client import ReviewModelFailed
from beacon.review_model.context import ReviewUnit, evidence_keys, quotable_lines
from beacon.text import one_line

# A shorter quote ("return x", "}") is in every file and proves nothing.
MIN_EVIDENCE_CHARS: Final = 8
# The quotes of one comment that are looked at; the rest are ignored.
MAX_QUOTES: Final = 3
# The quote kept with a comment, for the operator to read: one or a few lines.
MAX_EVIDENCE_CHARS: Final = 1000

# What some models write before their answer, in the answer.
_THINKING: Final = re.compile(r"\A\s*<think>.*?</think>", re.DOTALL)
# A JSON string (finished or not) or a bracket: brackets inside strings are text.
_STRING_OR_BRACKET: Final = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"?|[\[\]{}]')
MALFORMED: Final = "the review model did not answer with the JSON object it was asked for"


class MalformedReview(ReviewModelFailed):
    """The model answered, but not with the JSON it was asked for."""


class UnitAnswer(BaseModel):
    """The answer about one changed file. Keys it was not asked for are ignored."""

    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    # Checked one by one afterwards: one bad comment must not cost the rest.
    comments: list[Any] = Field(default_factory=list)


class FinalAnswer(BaseModel):
    """The consolidation's answer."""

    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    # Checked afterwards (``verdict_of``): an unknown word costs nothing else.
    verdict: Any = None
    # Checked afterwards, like the comments: a bad list costs nothing else.
    duplicates: Any = None
    comments: list[Any] = Field(default_factory=list)


class _Comment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str
    line: int
    # GitHub's own default.
    side: CommentSide = CommentSide.RIGHT
    body: str
    evidence: list[str] = Field(default_factory=list)
    # Checked afterwards (``title_of``): a bad title costs the title only.
    title: Any = None

    @field_validator("side", mode="before")
    @classmethod
    def _any_case(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("evidence", mode="before")
    @classmethod
    def _quotes(cls, value: object) -> list[str]:
        # One quote instead of a list is still a quote; anything else is none.
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [quote for quote in value if isinstance(quote, str)]
        return []


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where a comment may sit and what it may quote."""

    # path -> side -> the line numbers a comment may name.
    places: Mapping[str, Mapping[CommentSide, Collection[int]]]
    # ``context.quotable_lines``.
    quotable: Collection[str]

    @classmethod
    def of(cls, units: Iterable[ReviewUnit]) -> "Evidence":
        places: dict[str, Mapping[CommentSide, Collection[int]]] = {}
        quotable: set[str] = set()
        for unit in units:
            places[unit.path] = commentable(unit.lines)
            quotable |= quotable_lines(unit)
        return cls(places, quotable)

    def allows(self, comment: ReviewCommentIn) -> bool:
        return comment.line in self.places.get(comment.path, {}).get(comment.side, ())

    def support(self, quotes: list[str]) -> str | None:
        """The first of ``quotes`` that is a line of code that was shown, as
        the model wrote it; None when none is."""
        for quote in quotes[:MAX_QUOTES]:
            keys = evidence_keys(quote)
            if any(len(key) >= MIN_EVIDENCE_CHARS and key in self.quotable for key in keys):
                return quote.strip()
        return None


@dataclass(frozen=True, slots=True)
class ModelComment:
    """A comment the model drafted, with the quote of the code that kept it
    and its short title (None when the model gave none fit to keep)."""

    comment: ReviewCommentIn
    evidence: str
    title: str | None = None


@dataclass(frozen=True, slots=True)
class Checked:
    """The comments that survived, in the model's order, and how many were
    dropped because their quotes were not in the material."""

    comments: list[ModelComment]
    unverified: int


def parse[T: BaseModel](text: str, shape: type[T]) -> T:
    """The JSON object in the model's text, whatever is wrapped around it.

    Raises:
        MalformedReview: no such object, or one without any key asked for.
    """
    text = _THINKING.sub("", text, count=1)
    try:
        # RecursionError: brackets nested thousands deep.
        answer = shape.model_validate(_json(text))
    except (ValueError, RecursionError) as exc:
        # ValueError covers broken JSON and Pydantic's ValidationError.
        raise MalformedReview(MALFORMED) from exc
    if not answer.model_fields_set:
        # An object, but with none of the keys asked for.
        raise MalformedReview(MALFORMED)
    return answer


def _json(text: str) -> object:
    """The JSON from the first "{" to the last "}" of ``text``: a code fence or
    a sentence before and after the object is left out. A model that stops
    (``finish_reason`` "stop") right after a complete value, but before closing
    what holds it, has its brackets closed; anything else broken stays broken."""
    start = text.find("{")
    try:
        return json.loads(text[start : text.rfind("}") + 1])
    except json.JSONDecodeError:
        tail = text.rstrip(" \t\r\n`")
        if start == -1 or not tail.endswith(("}", "]")):
            raise
        body = tail[start:]
        return json.loads(body + _unclosed(body))


def _unclosed(body: str) -> str:
    """The closing brackets ``body`` lacks, innermost first."""
    closers: list[str] = []
    for token in _STRING_OR_BRACKET.findall(body):
        if token == "{":
            closers.append("}")
        elif token == "[":
            closers.append("]")
        elif token in ("}", "]") and closers:
            closers.pop()
    return "".join(reversed(closers))


def checked(
    items: list[Any],
    evidence: Evidence,
    *,
    limit: int,
    max_body_chars: int,
    known: Collection[ReviewCommentIn] = (),
) -> Checked:
    """The comments of ``items`` that can be stored as drafts: on a line
    ``evidence`` allows, quoting what it supports, not in ``known`` and not
    repeated; at most ``limit``. Each keeps the quote that proved it."""
    accepted: list[ModelComment] = []
    seen: set[ReviewCommentIn] = set(known)
    unverified = 0
    for item in items:
        parsed = _comment(item, max_body_chars)
        if parsed is None:
            continue
        comment, quotes, title = parsed
        # A path the model was not shown, or a line GitHub would refuse:
        # not a claim about unseen code, so not counted as one.
        if comment in seen or not evidence.allows(comment):
            continue
        quote = evidence.support(quotes)
        if quote is None:
            unverified += 1
            continue
        seen.add(comment)
        accepted.append(ModelComment(comment, clean(quote, MAX_EVIDENCE_CHARS), title))
        if len(accepted) == limit:
            break
    return Checked(accepted, unverified)


def verdict_of(given: Any) -> Verdict:
    """The model's verdict; ``unclear`` when it is missing or not one of the
    three words (the model's answer is untrusted data)."""
    if isinstance(given, str):
        with suppress(ValueError):
            return Verdict(given.strip().lower())
    return Verdict.UNCLEAR


def title_of(given: Any) -> str | None:
    """A finding's title as it can be stored: one line without control
    characters, cut to ``MAX_FINDING_TITLE``; None when the model gave no
    text (the panel then names the finding by its first sentence)."""
    if not isinstance(given, str):
        return None
    visible = "".join(char for char in given if char.isspace() or char.isprintable())
    flat = one_line(visible)
    if not flat:
        return None
    return flat if len(flat) <= MAX_FINDING_TITLE else flat[: MAX_FINDING_TITLE - 1] + "…"


def clean(text: str, limit: int) -> str:
    """``text`` as it can be stored: PostgreSQL refuses a NUL in a text
    value, and a model can write one (``\\u0000`` in JSON)."""
    text = text.replace("\x00", "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _comment(
    item: Any, max_body_chars: int
) -> tuple[ReviewCommentIn, list[str], str | None] | None:
    try:
        parsed = _Comment.model_validate(item)
    except ValidationError:
        return None
    body = clean(parsed.body, max_body_chars)
    if not body:
        return None
    comment = ReviewCommentIn(path=parsed.path, line=parsed.line, side=parsed.side, body=body)
    return comment, parsed.evidence, title_of(parsed.title)
