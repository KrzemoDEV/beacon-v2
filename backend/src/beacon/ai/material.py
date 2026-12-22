"""The material a model reads: untrusted text laid out so it cannot pass for
Beacon's own, and packed into a fixed room.

A generation (a spec, an ADR draft) sends what others wrote as **pieces**,
each sent whole or not at all and naming the source it would be cited as.
``pack`` decides what is sent: the head always (or nothing, when the head
alone does not fit), then the sections in the caller's order, piece by
piece, while they fit. The end of the order is what goes first when the
room runs short; a piece too large is skipped, and a smaller one after it
may still fit. A section may name at most its share of new sources, so an
early section cannot use up the list a later one needs. Only the sources of
pieces actually sent are returned, each once.

The layout keeps Beacon's lines apart from what others wrote. A section
starts with ``=== <title> ===``. Beacon's own lines start with ``| `` and a
word (``line`` makes untrusted text fit on one: one line, no secret, no
fence marker); every line someone else wrote starts with ``|   ``
(``quoted``). Everything sent is outbound text (``outbound``): what looks
like a credential is withheld (``secret_scan.redact``) and every ``<<`` is
broken up (``fence.escape``).
"""

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from beacon import secret_scan
from beacon.ai import fence
from beacon.ingest.redaction import cut
from beacon.ledger.digest import clean
from beacon.ledger.queries import Entry

# The prefix of a line someone else wrote (Beacon's own lines start "| " and a word).
TEXT_PREFIX: Final = "|   "


@dataclass(frozen=True, slots=True)
class Piece[S: Hashable]:
    """One unit of material, sent whole or not at all. ``text`` is ready to
    send (laid out, redacted, escaped); ``source`` is what it is cited as,
    or None when it names none."""

    text: str
    source: S | None = None


@dataclass(frozen=True, slots=True)
class Packed[S: Hashable]:
    """What ``pack`` sends: the material's lines in order, the sources of the
    pieces sent (first seen first, no repeats), and how many pieces were
    left out for lack of room or of their section's share of sources."""

    lines: tuple[str, ...]
    sources: tuple[S, ...]
    no_room: int
    over_share: int


def pack[S: Hashable](
    head: Sequence[Piece[S]],
    sections: Mapping[str, Sequence[Piece[S]]],
    order: Sequence[str],
    room: int,
    shares: Mapping[str, int] | None = None,
) -> Packed[S] | None:
    """What of ``head`` and ``sections`` fits ``room`` characters of
    material (each line counted with its line break); None when the head
    alone does not. ``shares`` caps the new sources of each section in
    ``order`` (None: no cap)."""
    left = room
    lines: list[str] = []
    sources: dict[S, None] = {}
    for piece in head:
        left -= len(piece.text) + 1
        lines.append(piece.text)
        if piece.source is not None:
            sources.setdefault(piece.source)
    if left < 0:
        return None
    no_room = 0
    over_share = 0
    for title in order:
        header: str | None = f"=== {title} ==="
        share = shares[title] if shares is not None else None
        for piece in sections.get(title, ()):
            # A source sent already (a KB page that was a passage too) is no new one.
            new_source = piece.source is not None and piece.source not in sources
            if new_source and share == 0:
                over_share += 1
                continue
            cost = len(piece.text) + 1 + (len(header) + 1 if header else 0)
            if cost > left:
                no_room += 1
                continue
            if header:
                lines.append(header)
                header = None
            lines.append(piece.text)
            left -= cost
            if piece.source is not None and new_source:
                sources.setdefault(piece.source)
                if share is not None:
                    share -= 1
    return Packed(
        lines=tuple(lines), sources=tuple(sources), no_room=no_room, over_share=over_share
    )


def entry_text(entry: Entry, max_chars: int) -> str:
    """A ledger entry: its header on a line of Beacon's own
    (``| [#12 ...]``), its text parts below it, indented like everything else
    someone wrote, so a body line shaped like a header stays part of this
    entry. At most about ``max_chars`` in all."""
    kind = f"{entry.type}/{entry.status}" if entry.status else entry.type
    subject = f" {line(entry.subject, 120)}:" if entry.subject else ""
    header = f"| [#{entry.seq} {kind} · trust={entry.trust}]{subject} {line(entry.summary)}"
    body = "\n".join(str(p.get("text", "")) for p in entry.body if p.get("kind") == "text")
    if not body.strip():
        return header
    return header + "\n" + quoted(outbound(body, max(max_chars - len(header), 1)))


def outbound(text: str, limit: int | None = None) -> str:
    """``text`` as it may leave Beacon: what looks like a credential
    withheld (before any cut, so a secret cannot slip past it), at most
    ``limit`` characters, no fence marker in it."""
    text = secret_scan.redact(text).strip()
    if limit is not None:
        text = cut(text, limit)
    return fence.escape(text)


def quoted(text: str) -> str:
    """Every line of ``text`` indented behind "|": no line of it can pass for
    a line of Beacon's own (an entry's header, a file's, a section's)."""
    return "\n".join(f"{TEXT_PREFIX}{row}" for row in text.splitlines()) or TEXT_PREFIX


def line(text: str, limit: int = 240) -> str:
    """Untrusted ``text`` for one of Beacon's own lines: one line, no
    control characters, no secret, no fence marker, at most ``limit``."""
    return fence.escape(clean(secret_scan.redact(text), limit))
