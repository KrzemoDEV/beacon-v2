"""A task's acceptance criteria: the task-list items of its ``acceptance``.

Plain Python, no FastAPI or SQLAlchemy imports, like ``domain/tasks.py``.

**The parsing rule** (the panel uses the same one, so both number the
criteria alike):

* a criterion is a line that, after its leading whitespace (any indent, so
  nested items count too), is a GitHub task-list item: a bullet (``-``,
  ``*`` or ``+``) or an ordered marker (``1.`` or ``1)``), whitespace, a box
  ``[ ]``, ``[x]`` or ``[X]``, whitespace, then the text;
* lines inside a fenced code block (between two lines starting with
  ```` ``` ````) are not parsed; an unclosed fence runs to the end;
* the text is the rest of the line with surrounding whitespace removed; an
  item with no text is not a criterion;
* criteria are numbered 1, 2, 3 ... in the order they appear (``n``).

The box written in the Markdown is ignored: whether a criterion is met is
stored apart, in two columns (the session's tick and the owner's check), so
the ``[x]`` of the text says nothing. That is also why ``text_sha`` hashes
the text alone: rewriting ``[ ]`` as ``[x]`` keeps the ticks.

**Ticks** (``tasks.acceptance_checks``) are a JSON list of dicts, one per
criterion that has at least one tick: ``{n, text_sha, session_at,
session_id, owner_at}``, the times as ISO 8601 strings or None. A tick
belongs to a criterion only while its ``text_sha`` matches the text.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# A whole line, trailing whitespace removed: (indent, marker, space), the
# box, then (space, text).
_ITEM = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)\[[ xX]\](\s+.*)$")
_FENCE = re.compile(r"^```")

Check = dict[str, Any]


@dataclass(frozen=True)
class Criterion:
    n: int
    text: str
    text_sha: str


def text_sha(text: str) -> str:
    """The SHA-256 of a criterion's text, hex: what a tick is tied to."""
    return hashlib.sha256(text.encode()).hexdigest()


def _lines(acceptance: str) -> Iterator[tuple[str, re.Match[str] | None]]:
    """Every line of ``acceptance``, with its match when it is a criterion
    (the rule in the module docstring), else None."""
    in_fence = False
    for raw in acceptance.splitlines():
        line = raw.rstrip()
        if _FENCE.match(line.lstrip()):
            in_fence = not in_fence
            yield raw, None
            continue
        item = None if in_fence else _ITEM.match(line)
        # An item with no text is not a criterion.
        yield raw, item if item is not None and item.group(2).strip() else None


def parse(acceptance: str | None) -> list[Criterion]:
    """The criteria of ``acceptance``, by the rule in the module docstring."""
    found: list[Criterion] = []
    for _, item in _lines(acceptance or ""):
        if item is not None:
            text = item.group(2).strip()
            found.append(Criterion(n=len(found) + 1, text=text, text_sha=text_sha(text)))
    return found


def numbered(acceptance: str) -> str:
    """``acceptance`` with each criterion's box replaced by its number
    (``- [ ] tests pass`` becomes ``- [1] tests pass``), for a session's brief:
    a model cannot count the items reliably itself. Every other line is kept
    as it is. The box carries no state (see above), so nothing is lost."""
    out: list[str] = []
    n = 0
    for raw, item in _lines(acceptance):
        if item is None:
            out.append(raw)
        else:
            n += 1
            out.append(f"{item.group(1)}[{n}]{item.group(2)}")
    return "\n".join(out)


def by_n(checks: list[Check], criteria: list[Criterion]) -> dict[int, Check]:
    """The ticks that still belong to a criterion, keyed by its ``n``. A tick
    whose text changed under it is left out."""
    shas = {c.n: c.text_sha for c in criteria}
    return {c["n"]: c for c in checks if shas.get(c["n"]) == c["text_sha"]}


def match(old: list[tuple[int, str]], new: list[Criterion]) -> dict[int, Criterion]:
    """Pair earlier criteria, given as ``(n, text_sha)``, with the criteria
    of an edited text: ``{position in old: new criterion}``.

    A criterion follows its text, not its number: one whose text is
    unchanged is paired even if an item was inserted above it. One whose
    text changed or is gone is not paired. Equal texts pair in order,
    the same number first.
    """
    unused = dict(enumerate(old))
    pairs: dict[int, Criterion] = {}
    for criterion in new:
        same = [i for i, (_, sha) in unused.items() if sha == criterion.text_sha]
        if not same:
            continue
        pick = next((i for i in same if unused[i][0] == criterion.n), same[0])
        del unused[pick]
        pairs[pick] = criterion
    return pairs


def carry_over(checks: list[Check], criteria: list[Criterion]) -> list[Check]:
    """The ticks after ``acceptance`` was edited to give ``criteria``: each
    tick moves with its text (``match``), a tick whose text is gone is
    dropped."""
    pairs = match([(c["n"], c["text_sha"]) for c in checks], criteria)
    return _sorted([{**checks[i], "n": criterion.n} for i, criterion in pairs.items()])


def set_tick(
    checks: list[Check],
    criterion: Criterion,
    column: str,
    at: datetime | None,
    session_id: str | None = None,
) -> list[Check]:
    """``checks`` with one column of one criterion set (``at``) or cleared
    (None). ``column`` is ``"owner"`` or ``"session"``. A tick that is
    already set keeps its first time. Entries with no tick left are dropped."""
    current = next(
        (c for c in checks if c["n"] == criterion.n and c["text_sha"] == criterion.text_sha),
        None,
    )
    entry: Check = dict(current) if current else _empty(criterion)
    if at is None:
        entry[f"{column}_at"] = None
        if column == "session":
            entry["session_id"] = None
    elif entry[f"{column}_at"] is None:
        entry[f"{column}_at"] = at.isoformat()
        if column == "session":
            entry["session_id"] = session_id
    others = [c for c in checks if c["n"] != criterion.n]
    return _sorted([*others, entry] if _ticked(entry) else others)


def clear_session_ticks(checks: list[Check]) -> list[Check]:
    """``checks`` without any session tick: a new attempt starts unticked.
    The owner's checks stay."""
    cleared = [{**c, "session_at": None, "session_id": None} for c in checks]
    return [c for c in cleared if _ticked(c)]


def parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def _empty(criterion: Criterion) -> Check:
    return {
        "n": criterion.n,
        "text_sha": criterion.text_sha,
        "session_at": None,
        "session_id": None,
        "owner_at": None,
    }


def _ticked(entry: Check) -> bool:
    return entry["session_at"] is not None or entry["owner_at"] is not None


def _sorted(checks: list[Check]) -> list[Check]:
    return sorted(checks, key=lambda c: c["n"])
