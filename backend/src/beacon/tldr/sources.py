"""The text a summary is of, read from the database.

The panel names a text (``kind`` and ``ref``) and never sends one: a route that
took any text would be an open door to the model. Every read of a summary reads
its source again, so a summary goes when its source does: a deleted task, a
retracted ledger entry, one whose source was quarantined.

A source knows whether its reader is about to **judge** it (a pull request, a
proposal, a task in review, an ADR draft). The next step of its summary then says
what to check and never what to decide: the text may come from whoever wants the
approval.
"""

import hashlib
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.clock import utcnow
from beacon.domain.reviews import BriefStatus, FindingState, Severity
from beacon.domain.status import turn_kind_for
from beacon.domain.tasks import TaskStatus
from beacon.domain.tldrs import TldrKind
from beacon.errors import NotFound
from beacon.kb.adr_content import AdrDraftContent
from beacon.ledger import queries
from beacon.ledger.schema import DECIDABLE
from beacon.models import (
    ChatMessage,
    Event,
    ExecutionSpec,
    KbAdrDraft,
    KbAdrRequest,
    Project,
    Pull,
    PullBrief,
    ReviewFinding,
    Task,
)
from beacon.reviews import findings, run_rows
from beacon.reviews.brief import Brief
from beacon.specs.content import SpecStatus

# Part of every source's hash: raise it when the prompt changes so much that
# the stored summaries should count as out of date.
PROMPT_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class Part:
    """One titled text. The title is Beacon's, the text someone else's."""

    title: str
    text: str


@dataclass(frozen=True, slots=True)
class Finding:
    """An open finding of a review."""

    finding_id: str
    severity: str
    title: str
    place: str
    failure: str


@dataclass(frozen=True, slots=True)
class Source:
    # What the model is told the text is ("a task of a coding agent").
    what: str
    parts: tuple[Part, ...]
    # The reader decides about it: no verdict in the summary.
    judged: bool = False
    # The worst first.
    findings: tuple[Finding, ...] = ()

    @property
    def sha(self) -> str:
        """SHA-256 of everything the model reads."""
        canonical = json.dumps(
            [
                PROMPT_VERSION,
                self.what,
                self.judged,
                [[part.title, part.text] for part in self.parts],
                [[f.severity, f.title, f.place, f.failure] for f in self.findings],
            ],
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


async def read(db: AsyncSession, kind: TldrKind, ref: str) -> Source:
    """
    Raises:
        NotFound: there is no such text, or none a model may read.
    """
    source = await _READERS[kind](db, ref)
    if source is None or not (source.parts or source.findings):
        raise NotFound(f"no {kind.value.replace('_', ' ')} to summarize at {ref!r}")
    return source


def _parts(*titled: tuple[str, str | None]) -> tuple[Part, ...]:
    """The parts that have a text."""
    return tuple(Part(title, text) for title, text in titled if text and text.strip())


def _listed(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


async def _task(db: AsyncSession, ref: str) -> Source | None:
    task = await db.get(Task, ref, populate_existing=True)
    if task is None:
        return None
    return Source(
        what="a task for a coding agent",
        judged=task.status == TaskStatus.REVIEW,
        parts=_parts(
            ("title", task.title),
            ("brief", task.brief),
            ("acceptance criteria", task.acceptance),
            ("result, as reported", task.result),
        ),
    )


async def _spec(db: AsyncSession, ref: str) -> Source | None:
    spec = await db.get(ExecutionSpec, ref, populate_existing=True)
    if spec is None or spec.status != SpecStatus.DONE:
        return None
    return Source(
        what="a plan a model wrote for a task, before a coding agent takes it",
        parts=_parts(
            ("complexity", f"{spec.complexity}: {spec.complexity_reason}"),
            ("approach", _listed(spec.approach)),
            ("tests", _listed(spec.tests)),
            ("risks", _listed(spec.risks)),
            ("open questions", _listed(spec.open_questions)),
        ),
    )


async def _review(db: AsyncSession, ref: str) -> Source | None:
    """The findings the review page shows, as of the last sync with GitHub."""
    pull = await db.get(Pull, ref, populate_existing=True)
    if pull is None:
        return None
    read_diff = await run_rows.last_read(db, pull.pull_id, pull.diff)
    found = [] if read_diff is None else await findings.of_diff(db, pull.pull_id, read_diff)
    still_open = [f for f in found if f.state == FindingState.OPEN.value]
    row = await db.get(
        PullBrief, (pull.pull_id, pull.head_sha, pull.base_branch), populate_existing=True
    )
    brief = (
        Brief.model_validate(row.content)
        if row is not None and row.status == BriefStatus.DONE.value
        else None
    )
    if brief is None and read_diff is None:
        return None
    parts = [Part("title", pull.title)]
    if brief is not None:
        parts.append(Part("what it is for", brief.markdown()))
    if read_diff is None:
        parts.append(Part("review", "no review has finished: what is wrong with it is not known"))
    else:
        parts.append(Part("review", _tally(still_open, outdated=read_diff != pull.diff)))
    return Source(
        what="the code review of a pull request: what it is for, and the open findings",
        judged=True,
        parts=tuple(parts),
        findings=tuple(
            Finding(
                finding_id=f.finding_id,
                severity=f.severity,
                title=f.title,
                place=f"{f.file}:{f.line}" if f.line else f.file,
                failure=f.failure,
            )
            for f in still_open
        ),
    )


def _tally(still_open: Sequence[ReviewFinding], *, outdated: bool) -> str:
    """How many findings are open, counted here: a model miscounts."""
    counts = ", ".join(
        f"{sum(f.severity == severity.value for f in still_open)} {severity.value}"
        for severity in Severity
    )
    said = f"{len(still_open)} open findings ({counts})"
    return f"{said}, of an earlier version of the changes" if outdated else said


async def _ledger_entry(db: AsyncSession, ref: str) -> Source | None:
    """Only what an agent may read as well: shared, not retracted, and not from a
    quarantined source. The panel shows its owner more than that."""
    slug, _, entry_id = ref.partition("/")
    if entry_id != entry_id.upper():  # one spelling, so one summary
        return None
    project_id = await db.scalar(select(Project.project_id).where(Project.slug == slug))
    if project_id is None:
        return None
    entry = await queries.get_entry(
        db,
        project_id,
        entry_id,
        now=utcnow(),
        include_private=False,
        include_hidden=False,
    )
    if entry is None:
        return None
    body = "\n".join(str(p.get("text", "")) for p in entry.body if p.get("kind") == "text")
    # The proposal itself stays "proposed" for good: its verdict is another entry.
    judged = (
        entry.type in DECIDABLE
        and entry.status == "proposed"
        and not await queries.verdicts(
            db,
            project_id,
            [entry.id],
            include_private=True,
            up_to_seq=sys.maxsize,
            include_hidden=True,
        )
    )
    return Source(
        what=f"an entry of a project's log, of type {entry.type}",
        judged=judged,
        parts=_parts(("subject", entry.subject), ("summary", entry.summary), ("text", body)),
    )


async def _session_answer(db: AsyncSession, ref: str) -> Source | None:
    """What the agent said when it stopped. The other events hold what the user
    asked, a tool call or a notice."""
    event = await db.get(Event, ref, populate_existing=True)
    if event is None or turn_kind_for(event.hook_event_name, event.message) != "finished":
        return None
    return Source(
        what="what a coding agent told its user", parts=_parts(("message", event.message))
    )


async def _chat_answer(db: AsyncSession, ref: str) -> Source | None:
    message = await db.get(ChatMessage, ref, populate_existing=True)
    if message is None or message.role != "assistant" or message.state != "complete":
        return None
    return Source(
        what="an assistant's answer in a chat about coding agents and their work",
        parts=_parts(("answer", message.content)),
    )


async def _adr_draft(db: AsyncSession, ref: str) -> Source | None:
    # isdecimal() alone accepts other scripts' digits, and a longer number is no id.
    # One spelling (no leading zeros), so one summary.
    if not (ref.isascii() and ref.isdecimal() and len(ref) <= 18 and ref == str(int(ref))):
        return None
    draft = await db.get(KbAdrDraft, int(ref), populate_existing=True)
    if draft is None or draft.content is None:
        return None
    # A draft lives and dies with its decision: one that was retracted or whose
    # source was quarantined is not written into the KB, nor told to a model.
    request = await db.get_one(KbAdrRequest, draft.request_id)
    seq = request.ledger_seq
    accepted = await queries.entries_by_seq(db, request.project_id, [seq], include_private=False)
    entry = accepted.get(seq)
    if entry is None or entry.retracted or entry.quarantined:
        return None
    content = AdrDraftContent.model_validate(draft.content)
    # Its reader can check the page against the change it was written from.
    pull = f"{draft.repo}#{draft.pull_number}" if draft.repo and draft.pull_number else None
    options = "\n".join(
        f"- {o.name}{' (chosen)' if o.chosen else ''}; "
        f"for: {'; '.join(o.pros) or 'nothing said'}; "
        f"against: {'; '.join(o.cons) or 'nothing said'}"
        for o in content.options
    )
    return Source(
        what="the draft of a page that records a technical decision",
        judged=True,
        parts=_parts(
            ("title", content.title),
            ("written from the pull request", pull),
            ("context", content.context),
            ("options", options),
            ("decision", content.decision),
            ("good consequences", _listed(content.consequences.positive)),
            ("bad consequences", _listed(content.consequences.negative)),
            ("open questions", _listed(content.open_questions)),
        ),
    )


_READERS: Final[dict[TldrKind, Callable[[AsyncSession, str], Awaitable[Source | None]]]] = {
    TldrKind.TASK: _task,
    TldrKind.SPEC: _spec,
    TldrKind.REVIEW: _review,
    TldrKind.LEDGER_ENTRY: _ledger_entry,
    TldrKind.SESSION_ANSWER: _session_answer,
    TldrKind.CHAT_ANSWER: _chat_answer,
    TldrKind.ADR_DRAFT: _adr_draft,
}
