"""What a spec holds, with its caps, and the small rules derived from it.

Spec text is model output over agent-written data (briefs, ledger entries,
KB pages, repository code): untrusted. Every stored string is capped here,
and the panel renders it as text or Markdown without links (docs/specs.md).
"""

import hashlib
import json
from enum import StrEnum
from typing import Annotated, Final, Literal, assert_never

from pydantic import BaseModel, ConfigDict, Field

from beacon.specs.tiers import Complexity


class SpecStatus(StrEnum):
    """One generation's progress."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


OPEN_STATUSES: Final = (SpecStatus.QUEUED.value, SpecStatus.RUNNING.value)

# Where a spec's context came from: "brief", "criteria · 3",
# "ledger #12 · <summary>", "KB · <title>", "code · <path>".
SourceKind = Literal["brief", "criteria", "ledger", "kb", "code"]
# What the panel's StatusPill shows, derived from the status and the edit.
DisplayState = Literal["generating", "generated", "edited", "failed"]

# Caps on everything stored: a section has at most MAX_ITEMS entries of at
# most MAX_ITEM_CHARS each, so a whole spec stays a few pages long.
MAX_ITEMS: Final = 20
MAX_ITEM_CHARS: Final = 1000
MAX_REASON_CHARS: Final = 500
MAX_SOURCES: Final = 50
MAX_SOURCE_REF_CHARS: Final = 300
MAX_SOURCE_TITLE_CHARS: Final = 200
MAX_ERROR_CHARS: Final = 500

Item = Annotated[str, Field(min_length=1, max_length=MAX_ITEM_CHARS)]
Items = Annotated[list[Item], Field(max_length=MAX_ITEMS)]
Reason = Annotated[str, Field(max_length=MAX_REASON_CHARS)]


class Source(BaseModel):
    """One piece of context the generation read."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SourceKind
    # The entry's number, the page's path, the file's path, the count of
    # criteria: whatever identifies it within its kind.
    ref: str = Field(max_length=MAX_SOURCE_REF_CHARS)
    title: str = Field(max_length=MAX_SOURCE_TITLE_CHARS)


class SpecGenerationError(Exception):
    """A generation that produced no spec. The message becomes the spec's
    ``error``, shown in the panel: a short sentence of Beacon's own (or the
    model endpoint's error, as a failed review shows it), never secrets,
    session text or material the model was given."""


class SpecEdit(BaseModel):
    """What the owner may change (``PUT /api/task-specs/{spec_id}``). A PUT:
    every field is replaced."""

    model_config = ConfigDict(extra="forbid")

    complexity: Complexity
    complexity_reason: Reason
    approach: Items
    tests: Items
    risks: Items
    open_questions: Items


class SpecContent(SpecEdit):
    """What one generation produces: the owner-editable fields plus the
    context it read (which the owner cannot change)."""

    sources: Annotated[list[Source], Field(max_length=MAX_SOURCES)] = []


def inputs_sha(title: str, brief: str, acceptance: str | None) -> str:
    """SHA-256 of what a generation reads of the task. A task whose sha
    differs from its spec's was edited since: the spec is stale."""
    # JSON of a list: unambiguous where the fields begin and end.
    canonical = json.dumps([title, brief, acceptance or ""], ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def display_state(status: SpecStatus, *, edited: bool) -> DisplayState:
    match status:
        case SpecStatus.QUEUED | SpecStatus.RUNNING:
            return "generating"
        case SpecStatus.FAILED:
            return "failed"
        case SpecStatus.DONE:
            return "edited" if edited else "generated"
        case _:
            assert_never(status)
