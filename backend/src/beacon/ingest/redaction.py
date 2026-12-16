"""Credential-shaped text in hook events, replaced before it is stored.

Used by the ingest for every new event and by the ``redact_stored_events``
job for rows stored before the ingest did this, so a new row and an old one
are redacted by exactly the same rules and limits.
"""

import logging
import unicodedata
from collections.abc import Iterator
from typing import Any

from beacon import secret_scan

log = logging.getLogger(__name__)

# The longest stored message, transcript turn and tmux capture: a longer
# message or capture is cut, a longer turn is refused by the ingest.
MESSAGE_LIMIT = 8000
TURN_LIMIT = 4000
CAPTURE_LIMIT = 4000
# The longest stored step result: one line of a tool's output (the reporter sends at most this).
RESULT_LIMIT = 300
# What the session list shows of a session's last message; the session page has all of it.
LIST_MESSAGE_LIMIT = 600
CUT_MARKER = "…"


def cut(text: str, limit: int) -> str:
    """``text`` unchanged if it fits in ``limit`` characters, else cut so that it is at most
    ``limit`` long and ends in ``…``. The marker is how the panel (and the reporter, which does
    the same on the machine) tells a cut message from a short one without knowing the limit."""
    return text if len(text) <= limit else text[: limit - 1] + CUT_MARKER


def _invisible(char: str) -> bool:
    """Whether ``char`` is a control, format or other invisible character (the Unicode
    categories starting with "C": line breaks, escapes, bidi overrides, byte order marks) or a
    line or paragraph separator (U+2028, U+2029), which some terminals also break a line on."""
    category = unicodedata.category(char)
    return category.startswith("C") or category in ("Zl", "Zp")


def single_line(text: str) -> str:
    """``text`` on one line: each run of invisible characters (``_invisible``) becomes one
    space, and the ends are stripped. Everything printable is kept as it came, so a path with
    two spaces, accents or an emoji survives; only what could break or disguise the line goes.

    For the short fields of a hook event the panel only shows (a branch, a project name): a
    field Beacon matches on is checked with it instead, never cleaned (see ``ingest/event.py``).
    """
    parts: list[str] = []
    for char in text:
        if not _invisible(char):
            parts.append(char)
        elif not parts or parts[-1] != " ":
            parts.append(" ")
    return "".join(parts).strip()


def optional_line(text: str | None) -> str | None:
    """``single_line`` for an optional field: None when nothing visible is left."""
    return (single_line(text) or None) if text is not None else None


def one_line(text: str | None, limit: int) -> str | None:
    """``text`` as one plain line of at most ``limit`` characters, ending in ``…`` if it was
    cut, or None when nothing visible is left. For short untrusted text a machine sends about
    itself or its tools (an OS name, a step result).

    Every invisible character (``_invisible``) becomes a space, and runs of whitespace one
    space. Only the first ``4 * limit`` characters are looked at, so a huge text costs no more
    than a short one; a text that went on past them is marked as cut as well, so that a secret
    the cut interrupted is still withheld (``withhold_cut_tail``).
    """
    if text is None:
        return None
    head = text[: 4 * limit]
    visible = "".join(" " if _invisible(char) else char for char in head)
    line = " ".join(visible.split())
    if not line:
        return None
    if len(text) > len(head):
        return line[: limit - 1] + CUT_MARKER
    return cut(line, limit)


# How much of the end of a cut text is checked for an interrupted secret: the last few
# words (a secret is one token, or a keyword and its value: ``Bearer ...``, ``password: ...``),
# and never more than TAIL_WINDOW characters, which bounds the work. TAIL_FILL is how many
# characters of filler are tried (the longest minimum any rule asks for is 36).
TAIL_WORDS = 6
TAIL_WINDOW = 1000
TAIL_FILL = 40


def _tail_start(text: str) -> int:
    """Where the last ``TAIL_WORDS`` words of ``text`` begin. A word that the window cuts
    in two is looked at from its middle; only a token over ``TAIL_WINDOW`` long (a huge
    JWT) can hide a secret's start that way."""
    stop = max(0, len(text) - TAIL_WINDOW)
    start = len(text)
    for _ in range(TAIL_WORDS):
        while start > stop and text[start - 1].isspace():
            start -= 1
        while start > stop and not text[start - 1].isspace():
            start -= 1
    return start


def _tail_fillers() -> Iterator[str]:
    """What a cut secret might have gone on with, shortest first. ``A`` is in every
    token alphabet; the second form has the dots of a JWT (``SG.x.y`` too) and both end in
    ``@`` so that ``scheme://user:password@host`` is completed as well."""
    for length in range(TAIL_FILL + 1):
        run = "A" * length
        yield run + "@"
        yield run + ".eyJ" + "A" * 16 + "." + "A" * 16 + "@"


def _tail_secret_start(tail: str) -> int | None:
    """Where in ``tail`` a secret that the end of ``tail`` interrupts begins, or None.

    The rules need a minimum length (``ghp_`` and 30 more characters), so ``ghp_aB3``
    cut off by the reporter matches none of them and would be kept. Instead of listing
    the prefixes again, the rules are asked: would ``tail`` plus some more characters
    match? A match that reaches into the filler is a secret the cut interrupted.
    """
    for filler in _tail_fillers():
        candidate = tail + filler
        starts = [
            match.start()
            for rule in secret_scan.OUTBOUND_RULES
            if not rule.whole_text  # a private key's marker is caught with the whole text
            for match in rule.pattern.finditer(candidate)
            if match.end() > len(tail)
        ]
        if starts:
            return min(starts)
    return None


def withhold_cut_tail(text: str) -> str:
    """``text`` (already redacted, without its cut marker) with a secret that the cut
    interrupted replaced by the scanner's marker. Never raises.

    The cost: a word at the very end of a cut text that would be a secret if it went
    on (``sk-learn``, a ``host:80`` URL) is withheld too. A text that is not cut never
    comes here.
    """
    try:
        start = _tail_start(text)
        found = _tail_secret_start(text[start:])
        return text if found is None else text[: start + found] + secret_scan.WITHHELD
    except Exception:
        log.exception("cut-tail scan failed; the text was withheld")
        return secret_scan.WITHHELD


def redact_text(text: str, limit: int) -> str:
    """``text`` with credential-shaped spans replaced by the scanner's marker,
    or entirely replaced if it cannot be scanned. Never raises.

    The outbound rules, not the entry rules: a command line is where
    ``GITHUB_TOKEN=...`` and ``--token=...`` turn up, and only the outbound set
    has ``token-assignment``. A text that ends in the cut marker is scanned
    without it (so no rule swallows it) and the secret the cut may have interrupted
    is withheld too (``withhold_cut_tail``). Cut to ``limit`` again afterwards (ending
    in ``…``, see ``cut``), because a short secret becomes the longer marker.
    """
    marked = text.endswith(CUT_MARKER)
    clean = secret_scan.redact_or_withhold(text[: -len(CUT_MARKER)] if marked else text)
    if marked and clean != secret_scan.WITHHELD:
        clean = withhold_cut_tail(clean) + CUT_MARKER
    return cut(clean, limit)


def scrub_result(text: str) -> str | None:
    """A step result as it came, or None when any part of it looks like a credential or it
    cannot be scanned. Never raises.

    The same rules and limits as ``redact_text``, but a result is dropped instead of redacted:
    it is a line picked from whatever a tool printed (a file's contents, say), and a line with
    one secret the rules know may well hold another they do not. The event is kept either way.
    """
    return text if redact_text(text, RESULT_LIMIT) == text else None


def scan_cost(text: str) -> int:
    """About what ``redact_text(text, ...)`` costs, counted in characters scanned once.

    The text is scanned once; a text that ends in the cut marker also has its tail scanned
    once per filler (``withhold_cut_tail``), so its cost grows with the tail, not the text.
    For a caller that must bound the work on untrusted text of any shape.
    """
    if not text.endswith(CUT_MARKER):
        return len(text)
    body = text[: -len(CUT_MARKER)]
    tail = len(body) - _tail_start(body)
    fillers = 2 * (TAIL_FILL + 1)  # the two forms of _tail_fillers, each length
    return len(text) + fillers * (tail + TAIL_FILL)


def redact_turns(turns: list[Any]) -> list[Any]:
    """A stored transcript (``[{"role": ..., "text": ...}, ...]``) with every
    turn's text redacted. Anything that is not such a turn is left as it is."""
    return [
        {**turn, "text": redact_text(turn["text"], TURN_LIMIT)}
        if isinstance(turn, dict) and isinstance(turn.get("text"), str)
        else turn
        for turn in turns
    ]


def redact_capture(tmux: dict[str, Any]) -> dict[str, Any]:
    """A stored tmux capture (``{"target": ..., "capture": ...}``) with the
    captured text redacted. A capture without such text is left as it is."""
    if not isinstance(tmux.get("capture"), str):
        return tmux
    return {**tmux, "capture": redact_text(tmux["capture"], CAPTURE_LIMIT)}
