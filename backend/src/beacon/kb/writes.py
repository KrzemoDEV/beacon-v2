"""State changes of Beacon-owned KB pages (``kb_writes`` rows), each with
its audit row and ``kb`` event.

The KB jobs act as internal principals of their own kind, ``kb`` (PLAN-004
§2.3): ``kb/kb-writer`` writes, ``kb/kb-poller`` notices human edits
between writes. They are not the chat (``orchestrator``): the audit log
tells them apart, and none of the chat's rights reach them.
"""

from datetime import datetime
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.kb import events
from beacon.models import KbWrite

WRITER = Principal(kind="kb", id="kb-writer")
POLLER = Principal(kind="kb", id="kb-poller")

# Audit actions (PLAN-004 §2.4).
WRITE = "kb.write"
CREATE = "kb.create"
RESOLVE = "kb.resolve"

# Why a page is in conflict (``models.KB_CONFLICT_REASONS``).
ConflictReason = Literal["edited", "deleted"]


def conflict_reason(stored: str | None) -> ConflictReason | None:
    """A ``conflict_reason`` column value as its type (the CHECK allows no other)."""
    match stored:
        case "edited" | "deleted" | None:
            return stored
        case _:
            raise ValueError(f"unknown conflict reason {stored!r}")


def set_state(write: KbWrite, state: str, now: datetime) -> None:
    """Move the page to ``state``; ``state_changed_at`` moves only when the
    state really changes, so a page that stays ``ok`` keeps the time it
    became ``ok``. A page leaves ``conflict`` without its reason."""
    if write.state != state:
        write.state = state
        write.state_changed_at = now
    if state != "conflict":
        write.conflict_reason = None


async def mark_conflict(
    db: AsyncSession,
    write: KbWrite,
    reason: ConflictReason,
    detail: str,
    now: datetime,
    actor: Principal = WRITER,
) -> None:
    """Someone else changed (or removed) a page Beacon owns: stop writing
    it until a human chooses Overwrite or Detach in the panel. ``detail``
    is the human-readable line (``last_error``)."""
    set_state(write, "conflict", now)
    write.conflict_reason = reason
    write.conflict_at = now
    write.last_error = detail
    audit.record(
        db,
        actor,
        WRITE,
        target=write.path,
        payload={"refused": detail},
        outcome="refused",
        # The reason word only: ``detail`` may quote what the KB answered.
        detail=f"kb conflict: page {reason}",
    )
    await events.announce(db, events.CONFLICT, project_id=write.project_id, path=write.path)
