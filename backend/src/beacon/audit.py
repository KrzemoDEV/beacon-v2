"""The audit log: one append-only row for every write, stamped with its principal.

``record()`` only adds the row to the caller's session; it never commits. The
audit row therefore commits or rolls back together with the change it
describes, so the log can never claim a write that did not happen.

Each row may carry a ``detail``: one short line a person reads in the panel
("wrong password", "from=queued to=done"). It is built by ``detail()`` from
values that are safe by construction (ids, slugs, enum values, counts,
booleans, reasons in Beacon's own words), never from a payload, a secret or
text someone typed (a password, a ledger entry, a session's report, a
human's reason: say "reason given" instead).
"""

import hashlib
import json
import logging
import re
import unicodedata
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from beacon import secret_scan
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.ingest.redaction import cut
from beacon.models import AUDIT_DETAIL_MAX, AuditEntry, AuditOutcome
from beacon.text import one_line

log = logging.getLogger(__name__)

Outcome = AuditOutcome

# What a fact of a detail may be. None leaves the fact out.
type Fact = str | int | bool | None

# An id someone other than Beacon chose (a session id a reporter sent), as
# ids and UUIDs look: letters, digits, ".", "_" and "-".
SAFE_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")


def digest(payload: Any) -> str | None:
    """SHA-256 of the payload's canonical JSON, or None for no payload.

    Canonical means key order and whitespace do not matter, so the same data
    always gives the same digest. ``default=str`` covers datetimes and the
    like.
    """
    if payload is None:
        return None
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _word(value: str | int | bool) -> str:
    # bool first: True is an int too, and would print as "True".
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def if_matches(value: str | None, pattern: re.Pattern[str] = SAFE_ID) -> str | None:
    """``value`` when all of it matches ``pattern``, else None (a fact that
    is None is left out of the detail).

    For values Beacon did not choose itself, such as a session id or the
    machine a task is pinned to: anything that is not shaped like an id
    could be a sentence someone wrote, and stays out of the log."""
    if value is None or pattern.fullmatch(value) is None:
        return None
    return value


def detail(note: str | None = None, /, **facts: Fact) -> str | None:
    """A row's detail: the ``key=value`` facts in the order given, then the
    note, as one clean line (``clean_detail``), or None when nothing is left.

    ``detail("max attempts reached (3/3)", outcome="lease_expired")`` gives
    ``"outcome=lease_expired max attempts reached (3/3)"``. A trailing
    underscore lets a fact be named after a Python keyword: ``from_="queued"``
    is written ``from=queued``.

    The ``/`` makes ``note`` positional-only, so a fact may be called
    ``note`` too without clashing with it.
    """
    parts = [
        f"{key.rstrip('_')}={_word(value)}" for key, value in facts.items() if value is not None
    ]
    if note:
        parts.append(note)
    return clean_detail(" ".join(parts))


def _visible_line(text: str) -> str:
    """``text`` as one line, uncut: line breaks, tabs and runs of spaces
    become single spaces, and every other control or invisible character
    (NUL, escape, a zero-width space, a bidi override; the Unicode "C"
    categories) is removed. What is left is exactly what a reader sees."""
    kept = "".join(
        char for char in text if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    return one_line(kept)


def clean_detail(text: str | None) -> str | None:
    """``text`` as one plain line of at most ``AUDIT_DETAIL_MAX`` characters
    (the end is cut with "…"), or None when it is empty or looks like it
    holds a secret.

    Both the text as given and the cleaned line are scanned, before the cut:
    a secret split by an invisible character ("passw\\u200bord=…") is
    readable only once that character is gone, and a cut could hide the end
    of one. A dropped detail costs a line in the panel; the row itself is
    still written.
    """
    if text is None:
        return None
    line = _visible_line(text)
    if secret_scan.scan([text, line]) is not None:
        # Never the text: it is what may hold the secret.
        log.warning("an audit detail looked like a secret and was left out")
        return None
    return cut(line, AUDIT_DETAIL_MAX) or None


def record(
    db: AsyncSession,
    actor: Principal,
    action: str,
    target: str | None = None,
    payload: Any = None,
    outcome: Outcome = "ok",
    *,
    payload_sha256: str | None = None,
    detail: str | None = None,
) -> AuditEntry:
    """Add one audit row to ``db``'s transaction (the caller commits).

    ``payload_sha256`` replaces the digest of ``payload`` when the thing
    written is bytes rather than JSON (a KB page: its SHA-256 proves which
    exact bytes were written). ``detail`` is cleaned again here
    (``clean_detail``), whoever built it."""
    entry = AuditEntry(
        at=utcnow(),
        actor_kind=actor.kind,
        actor_id=actor.id,
        action=action,
        target=target,
        payload_digest=payload_sha256 or digest(payload),
        outcome=outcome,
        detail=clean_detail(detail),
    )
    db.add(entry)
    return entry
