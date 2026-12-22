"""Writing an ADR draft with a model (decision #47).

The job ``kb.adr_draft`` (``kb/jobs.py``) marks the draft ``generating``,
commits, and calls ``generate``, which:

1. reads the request's accepted entry and its proposal (the agents' view:
   a private, retracted or quarantined decision gets no draft);
2. finds the change behind it (``adr_code.resolve``: the operator's pull
   request or comparison, else the proposing session's task, its branch,
   its commit);
3. gathers the material (``adr_context.gather``) and fits it to the
   model's context (``adr_context.fit``);
4. asks the model (``adr_prompts.ask``) and reads its answer
   (``adr_prompts.parse``), refusing one that cites what it was not sent.

No transaction is open while GitHub or the model answers: each read ends
its own transaction first. The model gets what is left of the job's time
(``GENERATE_TIMEOUT_SECONDS``) once the material is read, never more than
``MAX_MODEL_SECONDS`` and never less than ``MIN_MODEL_SECONDS``.
"""

import logging
import time
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai.client import shared as shared_ai
from beacon.config import Settings
from beacon.github.client import shared as shared_github
from beacon.kb import adr_code, adr_context, adr_prompts
from beacon.kb.adr_content import AdrDraftContent, AdrDraftError, AdrSource
from beacon.ledger import queries
from beacon.ledger.queries import Entry

log = logging.getLogger(__name__)

# The job's own limit (``kb/jobs.py`` registers the job with it).
GENERATE_TIMEOUT_SECONDS: Final = 300
# Not Final: tests lower it.
MAX_MODEL_SECONDS = 240.0
MIN_MODEL_SECONDS: Final = 20.0
# Kept free of the job's time to store the answer.
FINISH_SECONDS: Final = 15.0

GONE: Final = "the accepted entry is gone, private, retracted or quarantined"
OUT_OF_TIME: Final = "reading the context left the model no time to answer; generate it again"


@dataclass(frozen=True, slots=True)
class DraftInputs:
    draft_id: int
    request_id: int
    project_id: str
    # The accepted entry.
    ledger_seq: int
    supersedes_entry_id: str | None
    model: str
    # The operator's hints from the Generate dialog.
    pull: int | None
    compare: str | None


@dataclass(frozen=True, slots=True)
class Generated:
    content: AdrDraftContent
    sources: list[AdrSource]
    head_sha: str | None
    task_id: str | None
    repo: str | None
    pull_number: int | None


async def generate(db: AsyncSession, inputs: DraftInputs, settings: Settings) -> Generated:
    """The draft ``inputs`` asks for. No transaction is open when this is
    called, and none is while GitHub or the model answers.

    Raises:
        AdrDraftError: no draft came of it (the reason is stored).
    """
    # time.monotonic(): a clock that never jumps.
    deadline = time.monotonic() + GENERATE_TIMEOUT_SECONDS - FINISH_SECONDS
    ai = shared_ai(settings)
    github = shared_github(settings) if settings.github_enabled else None
    accepted, proposal = await _entries(db, inputs)
    trail = await adr_code.resolve(
        db,
        github,
        inputs.project_id,
        accepted,
        proposal,
        pull=inputs.pull,
        compare=inputs.compare,
    )
    gathered = await adr_context.gather(
        db,
        settings,
        ai=ai,
        project_id=inputs.project_id,
        accepted=accepted,
        proposal=proposal,
        trail=trail,
        supersedes_entry_id=inputs.supersedes_entry_id,
    )
    room = adr_prompts.Budget.of(settings, inputs.model)
    fitted = adr_context.fit(gathered, room.material_chars)
    left = deadline - time.monotonic()
    if left < MIN_MODEL_SECONDS:
        raise AdrDraftError(OUT_OF_TIME)
    log.info(
        "adr draft %d: asking %s with %d sources",
        inputs.draft_id,
        inputs.model,
        len(fitted.sources),
    )
    answer = await adr_prompts.ask(
        ai,
        inputs.model,
        adr_prompts.messages(fitted),
        timeout_seconds=min(MAX_MODEL_SECONDS, left),
        max_tokens=room.answer_tokens,
    )
    return Generated(
        content=adr_prompts.parse(answer, fitted.seqs, fitted.paths),
        sources=list(fitted.sources),
        head_sha=trail.head_sha,
        task_id=trail.task_id,
        repo=trail.repo,
        pull_number=trail.pull_number,
    )


async def _entries(db: AsyncSession, inputs: DraftInputs) -> tuple[Entry, Entry | None]:
    """The accepted entry and its proposal, in a read transaction of their own."""
    async with db.begin():
        accepted = (
            await queries.entries_by_seq(
                db, inputs.project_id, [inputs.ledger_seq], include_private=False
            )
        ).get(inputs.ledger_seq)
        if accepted is None or accepted.retracted or accepted.quarantined:
            raise AdrDraftError(GONE)
        proposal = None
        if accepted.derived_from:
            proposal = await queries.get_entry(
                db,
                inputs.project_id,
                accepted.derived_from[0],
                now=accepted.recorded_at,
                include_private=False,
                include_hidden=False,
            )
    return accepted, proposal
