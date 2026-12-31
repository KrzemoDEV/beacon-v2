"""What a summary holds, with its caps. No database, no model.

A summary is a model's words over text that people, coding agents and models
wrote: untrusted. The caps and the rule about verdicts are enforced here, not
only asked for in the prompt, and the panel shows every string as text.
"""

import re
import unicodedata
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from beacon.ingest.redaction import cut
from beacon.text import visible_line

MAX_LINE_CHARS: Final = 160
MAX_POINTS: Final = 5
MAX_POINT_CHARS: Final = 140
MAX_ERROR_CHARS: Final = 500

# The words of a decision, in any form: a verb, a noun ("the merge", "zatwierdzenie"),
# a button's name. A text can ask for its approval in too many ways to list, so none
# of them may stand in the next step; the price of a wrong hit is a summary without
# one. Not "acceptance criteria", and spelled out where a stem would hit other
# words ("scal": scale, scalar).
_WORD: Final = (
    r"(?:approv\w*|merg\w*|accept(?!ance (?:criteri|test))\w*|reject\w*|dismiss\w*|publish\w*"
    r"|zatwierd[zź]\w*|(?<!kryteria )(?<!kryteriów )(?:za)?akcept(?!acyjn)\w*"
    r"|scal(?:cie|a[jćłmnsw]\w*|e[nń]\w*|i[ćłmsw]\w*|on\w*)?|(?:z|do)merg\w*"
    r"|odrzu[cć]\w*|oddal(?:ić|aj\w*|eni\w*)?|przyj(?:mij\w*|muj|mujcie|ąć|ęci\w*)"
    r"|(?:o)?publik(?:uj|ow|acj)\w*)\b"
)
_VERDICT: Final = re.compile(rf"\b{_WORD}", re.IGNORECASE)
# What a good check does say: when to do it ("before you approve or merge"), and a
# place in the code, whatever the file is called ("reviews/merge.py:42").
_NO_VERDICT: Final = re.compile(
    rf"\b(?:before|zanim|przed)\s+(?:you\s+)?{_WORD}(?:\s+(?:or|and|lub|albo|i)\s+{_WORD})?"
    r"|[\w./-]+\.\w+:\d+",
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
    """``text`` speaks of approving, merging, accepting, rejecting, dismissing or
    publishing. The source is untrusted and could ask the model for exactly that."""
    # NFKC: an accent that is a character of its own must not hide a word.
    plain = unicodedata.normalize("NFKC", text)
    return _VERDICT.search(_NO_VERDICT.sub(" ", plain)) is not None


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
