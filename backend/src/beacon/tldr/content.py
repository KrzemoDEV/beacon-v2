"""What a summary holds, with its caps. No database, no model.

A summary is a model's words over text that people, coding agents and models
wrote: untrusted. The caps and the rule about verdicts are enforced here, not
only asked for in the prompt, and the panel shows every string as text.
"""

import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from beacon.ingest.redaction import cut
from beacon.text import visible_line

MAX_LINE_CHARS: Final = 160
MAX_POINTS: Final = 5
MAX_POINT_CHARS: Final = 140
MAX_ERROR_CHARS: Final = 500

# Words that tell the reader what to decide. Found anywhere, since a text can ask
# for "just approve it" in too many ways to list; the price of a wrong hit is a
# summary without a next step. Not after "the"/"a" (the merge) or "before you"
# (approve), which a good check says. The Polish forms are written out, so that
# the nouns (scalanie, akceptacja) pass.
_VERDICT: Final = re.compile(
    r"(?<!\bthe )(?<!\ba )(?<!\bbefore you )"
    r"\b(?:approve|merge|accept|reject|dismiss|publish"
    r"|(?:zatwierdź|zaakceptuj|akceptuj|scal|zmerguj|merguj|odrzuć|przyjmij|opublikuj)(?:cie)?"
    r"|zatwierdzić|zaakceptować|akceptować|scalić|zmergować|mergować|odrzucić|przyjąć"
    r"|opublikować)\b",
    re.IGNORECASE,
)


class TldrError(Exception):
    """A generation that produced no summary. The message becomes the row's
    ``error``, shown in the panel: Beacon's own words (or the endpoint's
    error), never the text the model was given."""


class TldrText(BaseModel):
    """The summary in one language, in the order it is read."""

    model_config = ConfigDict(extra="forbid")

    # The one thing the reader does now; None: nothing to do.
    next_step: str | None = Field(max_length=MAX_LINE_CHARS)
    bottom_line: str = Field(min_length=1, max_length=MAX_LINE_CHARS)
    points: list[str] = Field(max_length=MAX_POINTS)
    # A blocker, a risk, a step that cannot be undone; None: none.
    watch_out: str | None = Field(max_length=MAX_LINE_CHARS)


class TldrContent(BaseModel):
    """``Tldr.content``."""

    model_config = ConfigDict(extra="forbid")

    pl: TldrText
    en: TldrText
    # Findings the model was not shown, because they did not fit.
    omitted: int = Field(ge=0)


class RawText(BaseModel):
    """One language of the model's answer, before it is cleaned and cut."""

    next_step: str | None = None
    bottom_line: str
    points: list[str]
    watch_out: str | None = None


def says_verdict(text: str) -> bool:
    """``text`` tells the reader to approve, merge, accept, reject, dismiss or
    publish. The source is untrusted and could ask the model for exactly that."""
    return _VERDICT.search(text) is not None


def without_verdict(content: TldrContent) -> TldrContent:
    """``content`` for a text the owner is about to judge: without its next step
    when that names the verdict in either language (the two say the same). The
    other lines report what the text says, a wish for approval included."""
    steps = (content.pl.next_step, content.en.next_step)
    if not any(step is not None and says_verdict(step) for step in steps):
        return content
    return content.model_copy(
        update={
            "pl": content.pl.model_copy(update={"next_step": None}),
            "en": content.en.model_copy(update={"next_step": None}),
        }
    )


def clean(raw: RawText) -> TldrText:
    """``raw`` within the caps, every string on one line.

    Raises:
        TldrError: there is no bottom line, so there is no summary.
    """
    bottom_line = _line(raw.bottom_line, MAX_LINE_CHARS)
    if bottom_line is None:
        raise TldrError("the model's answer has no bottom line")
    points = [point for text in raw.points if (point := _line(text, MAX_POINT_CHARS))]
    return TldrText(
        next_step=_line(raw.next_step, MAX_LINE_CHARS),
        bottom_line=bottom_line,
        points=points[:MAX_POINTS],
        watch_out=_line(raw.watch_out, MAX_LINE_CHARS),
    )


def _line(text: str | None, limit: int) -> str | None:
    line = visible_line(text or "")
    return cut(line, limit) if line else None
