"""Accepting a decision creates its ADR page (ADR-042 §3).

When the panel user accepts a proposed decision in a project with a KB
space, the acceptance (same transaction) records a ``kb_adr_requests`` row,
unique per decision, and queues ``kb.create_adr``. The job:

1. lists the KB and takes the next free number in ``<kb_path>/30-Decisions/``
   (highest ``ADR-NNN`` + 1, at least three digits), copying the separator
   and slug style of the project's newest ADR (``ADR-021_Title`` or
   ``ADR-042-slug``);
2. renders the page from the project's template, first found of
   ``<kb_path>/_templates/decision``, ``<kb_path>/30-Decisions/_TEMPLATE_Decision``
   and a built-in one: the template's nested ``frontmatter:`` map becomes
   the page's front matter (``ADR-XXX`` -> the number, ``${date.today()}``
   -> today, ``status: accepted``), ``|^|`` and ``{{...}}`` become the
   title, and the decision's content goes under ``## Context`` and
   ``## Decision`` (other sections stay as the template has them); a
   ``## Ledger entries`` list is appended;
3. **creates** the page: the adapter checks it does not exist right before
   writing. If the number was taken meanwhile, it re-lists and takes the
   next one. Beacon never edits the page afterwards: from now on the KB page
   is the truth;
4. stores ``kb_ref`` on the request and in the ledger's compacted view.

When the acceptance replaces a decision that was in force (and not
retracted), the request records that entry (``supersedes_entry_id``, read at
acceptance: by the time the job runs the compacted view has moved on). The
job looks up that entry's ADR page when it renders the new one, so a page
created meanwhile is found, and the new page says ``Supersedes: [[<old
page>]]`` under ``## Decision`` (``supersedes_ref`` keeps what it named).
The old page is left as it is: marking it superseded is the human's edit.

A failure is retried with growing delays; after ``MAX_ATTEMPTS`` the
request is ``failed`` and the panel offers Retry. Retrying never creates a
second page: the request is unique per decision, and a page left by an
attempt that crashed after writing is found by its ``beacon-entry`` marker.

``private`` decisions never get a page.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, SQLColumnExpression, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.errors import Conflict, NotFound
from beacon.kb import events, frontmatter, guard, paths, sanitize, writes
from beacon.kb.base import KbConflict, KbError, KnowledgeBase
from beacon.ledger import append, queries, review
from beacon.ledger.queries import Entry
from beacon.ledger.schema import DECIDABLE
from beacon.models import KbAdrRequest, LedgerCurrent, LedgerEntry, LedgerRetracted, Project
from beacon.worker import jobs

log = logging.getLogger(__name__)

JOB = "kb.create_adr"
MAX_ATTEMPTS = 5
# How many numbers to try when pages keep appearing under our feet.
NUMBER_TRIES = 5
# How many of the newest ADRs a retry reads to find its own earlier page.
MARKER_CHECK = 3
MARKER = "beacon-entry"
# Every verdict, whatever its seq (``queries.verdicts`` takes an upper bound).
_ANY_SEQ = 2**63 - 1

BUILTIN_TEMPLATE = """---
frontmatter:
  decision_id: ADR-XXX
  date: "${date.today()}"
  status: accepted
---
# ADR-XXX: |^|

## Context

## Options considered
_Not recorded in the Beacon ledger._

## Decision

## Consequences
_To be written._
"""
# Front matter keys that describe a SilverBullet template, not the page.
TEMPLATE_KEYS = frozenset(
    [
        "tags",
        "description",
        "displayName",
        "hooks",
        "frontmatter",
        "command",
        "suggestedName",
        "confirmName",
        "openIfExists",
    ]
)
_PLACEHOLDER = re.compile(r"\{\{[^{}\n]*\}\}")
_ADR_TOKEN = re.compile(r"ADR-(?:XXX|NNN)")
_TODAY = re.compile(r"\$\{\s*date\.today\(\)\s*\}|\{\{\s*today\s*\}\}")
_STATUS_LINE = re.compile(r"^([ \t]*)\*\*Status:.*$", re.MULTILINE | re.IGNORECASE)
# The named group (?P<name>...) is read back as match["name"].
_SLUG_STYLE = re.compile(r"^ADR(?P<sep>[-_])\d{3,}(?P<word_sep>[-_])(?P<rest>.+)$")


# --- naming --------------------------------------------------------------------------


@dataclass(frozen=True)
class Style:
    sep: str = "-"
    word_sep: str = "-"
    title_case: bool = False


def decision_pages(page_paths: set[str], kb_path: str) -> dict[int, str]:
    """ADR number -> page path, for the project's decisions folder."""
    found: dict[int, str] = {}
    for path in page_paths:
        number = paths.adr_number(path, kb_path)
        if number is not None:
            found.setdefault(number, path)
    return found


def next_number(page_paths: set[str], kb_path: str) -> int:
    """One more than the highest ADR number (gaps are never filled: a
    number once used stays used, even if its page was deleted)."""
    return max(decision_pages(page_paths, kb_path), default=0) + 1


def style_of(page_paths: set[str], kb_path: str) -> Style:
    """The naming style of the project's newest ADR."""
    adrs = decision_pages(page_paths, kb_path)
    if not adrs:
        return Style()
    match = _SLUG_STYLE.match(paths.basename(adrs[max(adrs)]))
    if match is None:
        return Style()
    return Style(
        sep=match["sep"],
        word_sep=match["word_sep"],
        title_case=any(c.isupper() for c in match["rest"]),
    )


def slug(title: str, style: Style, max_words: int = 8) -> str:
    """``"Use Postgres 17 for the queue"`` -> ``use-postgres-17-for-the-queue``
    (or ``Use_Postgres_17_For_The_Queue``). ASCII only: accents are folded,
    anything else is dropped."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.findall(r"[A-Za-z0-9]+", ascii_title)[:max_words] or ["decision"]
    if style.title_case:
        return style.word_sep.join(w[:1].upper() + w[1:] for w in words)
    return style.word_sep.join(w.lower() for w in words)


def page_path(kb_path: str, number: int, title: str, style: Style) -> str:
    name = f"ADR{style.sep}{number:03d}{style.word_sep}{slug(title, style)}"
    return f"{kb_path}/{paths.DECISIONS_FOLDER}/{name}"


# --- rendering ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdrContent:
    """What Beacon knows about the decision, already made inert."""

    title: str
    context: str
    decision: str
    ledger_lines: tuple[str, ...]
    entry_id: str


def _fill(value: Any, replacements: dict[str, str]) -> Any:
    """Apply the placeholders to every string in a front matter value."""
    if isinstance(value, str):
        value = _TODAY.sub(replacements["today"], value)
        value = _ADR_TOKEN.sub(replacements["adr"], value)
        return value.replace("|^|", replacements["title"])
    if isinstance(value, list):
        return [_fill(v, replacements) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, replacements) for k, v in value.items()}
    return value


def _sections(body: str) -> list[tuple[str | None, list[str]]]:
    """The body split at ``## `` headings: (heading line or None, lines)."""
    parts: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in body.split("\n"):
        if line.startswith("## "):
            parts.append((line, []))
        else:
            parts[-1][1].append(line)
    return parts


def render(template: str | None, *, number: int, today: date, content: AdrContent) -> str:
    """The new ADR page. ``template`` is the template page's text (None:
    the built-in one)."""
    try:
        meta, body = frontmatter.split(template or BUILTIN_TEMPLATE)
    except frontmatter.FrontMatterError:
        log.warning("the ADR template has broken front matter; using the built-in one")
        meta, body = frontmatter.split(BUILTIN_TEMPLATE)
    adr = f"ADR-{number:03d}"
    # The title only goes into the page as plain words: no markup at all.
    plain_title = sanitize.link_alias(content.title, 150)
    replacements = {"today": today.isoformat(), "adr": adr, "title": plain_title}

    nested = meta.get("frontmatter")
    if isinstance(nested, dict):
        page_meta = dict(nested)
    elif "template" in str(meta.get("tags", "")):
        page_meta = {k: v for k, v in meta.items() if k not in TEMPLATE_KEYS}
    else:
        page_meta = dict(meta)
    page_meta = _fill(page_meta, replacements)
    if "decision_id" in page_meta:
        page_meta["decision_id"] = adr
    page_meta["status"] = "accepted"
    page_meta[MARKER] = content.entry_id

    body = _TODAY.sub(replacements["today"], body)
    body = _ADR_TOKEN.sub(adr, body)
    body = body.replace("|^|", plain_title)
    body = _PLACEHOLDER.sub(plain_title, body)
    body = _STATUS_LINE.sub(
        lambda m: f"{m.group(1)}**Status: accepted** (in Beacon, {today.isoformat()}).", body
    )
    if not re.search(r"^# ", body, re.MULTILINE):
        body = f"# {adr}: {plain_title}\n\n{body.lstrip()}"

    filled = {"## context": content.context, "## decision": content.decision}
    out: list[str] = []
    for heading, lines in _sections(body):
        if heading is not None:
            out.append(heading)
            key = heading.strip().lower()
            if key in filled:
                out += ["", filled[key], ""]
                continue
        out += lines
    text = "\n".join(out).rstrip()
    text += "\n\n## Ledger entries\n" + "\n".join(content.ledger_lines) + "\n"
    return f"---\n{frontmatter.dumps(page_meta)}---\n{text}"


def supersedes_line(kb_ref: str) -> str:
    """``Supersedes: [[<page>]]``, or the path as inert text when it cannot
    go into a link as it is."""
    if paths.linkable(kb_ref):
        return f"Supersedes: [[{kb_ref}]]"
    return f"Supersedes: {sanitize.inline(kb_ref)}"


def content_of(
    accepted: Entry,
    proposal: Entry | None,
    today: date,
    panel_url: str | None,
    slug_: str,
    supersedes_ref: str | None = None,
) -> AdrContent:
    source = proposal or accepted
    body_text = "\n\n".join(
        str(part.get("text", "")) for part in source.body if part.get("kind") == "text"
    )
    who = (
        f"{source.agent or source.actor_kind}@{source.machine}"
        if source.machine
        else source.actor_kind
    )
    context = sanitize.block(body_text) if body_text.strip() else ""
    origin = (
        f"Proposed by {sanitize.inline(who, 80)} in the Beacon ledger as entry "
        f"{source.seq} ({source.type}, subject {sanitize.inline(source.subject, 120)})."
    )
    context = f"{context}\n\n{origin}" if context else origin
    decision = (
        f"{sanitize.inline(accepted.summary)}\n\nAccepted in Beacon by the panel user on "
        f"{today.isoformat()}."
    )
    if supersedes_ref is not None:
        # Only named here: the old page is the human's and is never edited.
        decision += f"\n\n{supersedes_line(supersedes_ref)}"
    lines = []
    for entry in [e for e in (proposal, accepted) if e is not None]:
        line = (
            f"- {entry.seq} · {entry.type}/{entry.status} · "
            f"{sanitize.inline(entry.summary)} · {entry.id}"
        )
        if panel_url:
            line += f" · [panel]({panel_url}/projects/{slug_}?tab=ledger&entry={entry.id})"
        lines.append(line)
    return AdrContent(
        title=accepted.summary,
        context=context,
        decision=decision,
        ledger_lines=tuple(lines),
        entry_id=accepted.id,
    )


# --- the acceptance listener -------------------------------------------------------------


@review.on_accepted
async def request_adr(db: AsyncSession, project: Project, accepted: Entry) -> None:
    """Record the ADR to create (database only: this runs inside the
    acceptance). Nothing for an unlinked project or a private decision."""
    if project.kb_path is None or accepted.visibility == "private" or accepted.subject is None:
        return
    supersedes_entry_id = await _in_force_before(db, project.project_id, accepted)
    request_id = await db.scalar(
        insert(KbAdrRequest)
        .values(
            project_id=project.project_id,
            ledger_seq=accepted.seq,
            entry_id=accepted.id,
            supersedes_entry_id=supersedes_entry_id,
            subject=accepted.subject,
            state="pending",
            attempts=0,
            created_at=accepted.recorded_at,
        )
        # Unique per decision: accepting twice (it cannot happen through the
        # review queue, but a retried request could) queues one page.
        .on_conflict_do_nothing(index_elements=["project_id", "ledger_seq"])
        .returning(KbAdrRequest.id)
    )
    if request_id is not None:
        await enqueue(db, request_id, "first")


async def _in_force_before(db: AsyncSession, project_id: str, accepted: Entry) -> str | None:
    """The accepted entry that was in force on ``accepted``'s subject just
    before it. The acceptance has moved the compacted view's slot already,
    so this reads the log: the slot holds the newest accepted entry and is
    cleared when that entry is retracted, so the newest earlier acceptance
    is the one in force unless it was retracted (then nothing was)."""
    previous = await db.execute(
        select(LedgerEntry.id, _retracted(project_id, LedgerEntry.id))
        .where(
            LedgerEntry.project_id == project_id,
            LedgerEntry.subject == accepted.subject,
            LedgerEntry.type.in_(DECIDABLE),
            LedgerEntry.status == "accepted",
            LedgerEntry.seq < accepted.seq,
        )
        .order_by(LedgerEntry.seq.desc())
        .limit(1)
    )
    row = previous.first()
    if row is None or row.retracted:
        return None
    entry_id: str = row.id
    return entry_id


def _retracted(project_id: str, entry_id: str | SQLColumnExpression[str]) -> ColumnElement[bool]:
    """Whether the entry was retracted, as a column named ``retracted``."""
    return (
        exists()
        .where(LedgerRetracted.project_id == project_id, LedgerRetracted.entry_id == entry_id)
        .label("retracted")
    )


async def adr_page_of(db: AsyncSession, project_id: str, entry_id: str | None) -> str | None:
    """The ADR page Beacon created for the accepted entry ``entry_id``, while
    that entry is not retracted. None while its request is still pending."""
    if entry_id is None:
        return None
    found = await db.execute(
        select(KbAdrRequest.kb_ref, _retracted(project_id, entry_id)).where(
            KbAdrRequest.project_id == project_id, KbAdrRequest.entry_id == entry_id
        )
    )
    row = found.first()
    if row is None or row.retracted:
        return None
    kb_ref: str | None = row.kb_ref
    return kb_ref


async def superseded_by_accepting(db: AsyncSession, project_id: str, entry: Entry) -> str | None:
    """The ADR page accepting the proposal ``entry`` now would replace: the
    page of the decision in force on its subject. None once the proposal has
    a verdict (or ``entry`` is not a proposal): there is nothing left to
    accept, and the accepted slot may hold the entry's own decision."""
    if entry.status != "proposed" or entry.subject is None:
        return None
    if await queries.verdicts(
        db,
        project_id,
        [entry.id],
        include_private=True,
        up_to_seq=_ANY_SEQ,
        include_hidden=True,
    ):
        return None
    current = await db.get(LedgerCurrent, (project_id, entry.subject))
    return await adr_page_of(db, project_id, current.accepted_entry_id if current else None)


async def enqueue(db: AsyncSession, request_id: int, key: str, delay: float = 0) -> None:
    """Queue one attempt. ``key`` makes the job unique, so a request is
    never queued twice for the same attempt."""
    run_after = datetime.now(UTC) + timedelta(seconds=delay) if delay else None
    await jobs.enqueue(
        db,
        JOB,
        {"request_id": request_id},
        run_after=run_after,
        dedupe_key=f"{JOB}:{request_id}:{key}",
    )


# --- the job ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Draft:
    path: str
    number: int
    text: str
    template_path: str | None


async def _entries(db: AsyncSession, request: KbAdrRequest) -> tuple[Entry, Entry | None]:
    accepted = (
        await queries.entries_by_seq(
            db, request.project_id, [request.ledger_seq], include_private=False
        )
    ).get(request.ledger_seq)
    if accepted is None or accepted.retracted or accepted.quarantined:
        raise NotFound("the accepted entry is gone, private, retracted or quarantined")
    proposal = None
    if accepted.derived_from:
        proposal = await queries.get_entry(
            db,
            request.project_id,
            accepted.derived_from[0],
            now=accepted.recorded_at,
            include_private=False,
            include_hidden=False,
        )
    return accepted, proposal


async def draft(
    kb: KnowledgeBase,
    project: Project,
    accepted: Entry,
    proposal: Entry | None,
    *,
    today: date,
    panel_url: str | None,
    supersedes_ref: str | None = None,
    page_paths: set[str] | None = None,
) -> Draft:
    """The page that would be created now (also the panel's preview)."""
    assert project.kb_path is not None
    if page_paths is None:
        page_paths = {meta.path for meta in await kb.list_pages()}
    template_path = paths.find_template(page_paths, project.kb_path)
    template = None
    if template_path is not None:
        page = await kb.read(template_path)
        template = page.text if page is not None else None
    number = next_number(page_paths, project.kb_path)
    content = content_of(accepted, proposal, today, panel_url, project.slug, supersedes_ref)
    path = page_path(
        project.kb_path, number, accepted.summary, style_of(page_paths, project.kb_path)
    )
    text = render(template, number=number, today=today, content=content)
    return Draft(path=path, number=number, text=text, template_path=template_path)


async def _earlier_page(
    kb: KnowledgeBase, page_paths: set[str], kb_path: str, entry_id: str
) -> tuple[str, int] | None:
    """An ADR an earlier, crashed attempt already created for this entry."""
    adrs = decision_pages(page_paths, kb_path)
    for number in sorted(adrs, reverse=True)[:MARKER_CHECK]:
        page = await kb.read(adrs[number])
        if page is None:
            continue
        try:
            meta, _ = frontmatter.split(page.text)
        except frontmatter.FrontMatterError:
            continue
        if meta.get(MARKER) == entry_id:
            return adrs[number], number
    return None


async def create(
    kb: KnowledgeBase,
    project: Project,
    accepted: Entry,
    proposal: Entry | None,
    *,
    entry_id: str,
    supersedes_ref: str | None,
    today: date,
    panel_url: str | None,
) -> tuple[str, int, str | None]:
    """Create the page (KB calls only); returns (path, number, sha256 of
    what was written, or None when an earlier attempt's page was adopted)."""
    assert project.kb_path is not None
    for _ in range(NUMBER_TRIES):
        page_paths = {meta.path for meta in await kb.list_pages()}
        earlier = await _earlier_page(kb, page_paths, project.kb_path, entry_id)
        if earlier is not None:
            return earlier[0], earlier[1], None
        # The listing is passed in, so draft() reads only the template.
        planned = await draft(
            kb,
            project,
            accepted,
            proposal,
            today=today,
            panel_url=panel_url,
            supersedes_ref=supersedes_ref,
            page_paths=page_paths,
        )
        try:
            await kb.create(planned.path, planned.text)
        except KbConflict:
            # The number was taken between the listing and the write (or the
            # read-back differed): list again and take the next one.
            continue
        return planned.path, planned.number, guard.sha256(planned.text.encode())
    raise KbError(f"no free ADR number after {NUMBER_TRIES} tries")


async def run_request(
    db: AsyncSession,
    kb: KnowledgeBase | None,
    request_id: int,
    *,
    now: datetime,
    panel_url: str | None,
) -> KbAdrRequest | None:
    """One attempt at a request (the ``kb.create_adr`` job). The caller
    commits; failures are recorded, never raised, so they commit too.

    Read, then the KB, then write: the read transaction ends before the
    first KB call, so nothing is held while the KB answers (no row lock, no
    read of ``projects`` or the ledger, which a project delete's DDL waits
    for). The request is locked and checked again before the outcome is
    written."""
    request = await db.get(KbAdrRequest, request_id, with_for_update=True)
    if request is None or request.state != "pending":
        return request  # done, failed, or gone: retries are no-ops
    project = await db.get(Project, request.project_id)
    if project is None or project.kb_path is None:
        return await _fail(db, request, "the project has no KB path any more", now)
    if kb is None or not kb.writable:
        return await _fail(db, request, "KB writes are off (BEACON_KB_WRITE_URL is not set)", now)
    try:
        accepted, proposal = await _entries(db, request)
    except NotFound as exc:
        return await _fail(db, request, exc.message, now)
    # Looked up now, not at acceptance: the replaced decision's own page may
    # have been created since (two acceptances close together).
    supersedes_ref = await adr_page_of(db, request.project_id, request.supersedes_entry_id)
    entry_id = request.entry_id
    # Nothing is written yet: this only ends the read. The rows read stay
    # loaded (the sessions do not expire them on commit).
    await db.commit()
    failure: KbError | None = None
    try:
        path, number, digest = await create(
            kb,
            project,
            accepted,
            proposal,
            entry_id=entry_id,
            supersedes_ref=supersedes_ref,
            today=now.date(),
            panel_url=panel_url,
        )
    except KbError as exc:
        failure = exc

    request = await db.get(KbAdrRequest, request_id, with_for_update=True, populate_existing=True)
    if request is None or request.state != "pending":
        return request  # deleted with its project, or finished by another attempt
    request.attempts += 1
    if failure is not None:
        request.error = str(failure)[:500]
        if request.attempts >= MAX_ATTEMPTS:
            return await _fail(db, request, request.error, now)
        # 1, 2, 4, 8 minutes.
        delay = 60 * 2 ** (request.attempts - 1)
        await enqueue(db, request.id, f"attempt-{request.attempts + 1}", delay=delay)
        return request

    request.supersedes_ref = supersedes_ref
    request.state = "created"
    request.kb_ref = path
    request.adr_number = number
    request.error = None
    request.done_at = now
    current = await db.get(LedgerCurrent, (request.project_id, request.subject))
    if current is not None and current.accepted_entry_id == request.entry_id:
        await append.set_kb_ref(db, request.project_id, request.subject, path)
    audit.record(
        db,
        writes.WRITER,
        writes.CREATE,
        target=path,
        payload={"adopted": path} if digest is None else None,
        payload_sha256=digest,
        detail=audit.detail(
            "adopted an existing page" if digest is None else None,
            adr=number,
            entry=request.entry_id,
        ),
    )
    await events.announce(db, events.ADR_CREATED, project_id=request.project_id, path=path)
    return request


async def _fail(
    db: AsyncSession, request: KbAdrRequest, reason: str, now: datetime
) -> KbAdrRequest:
    request.state = "failed"
    request.error = reason[:500]
    request.done_at = now
    await events.announce(db, events.ADR_FAILED, project_id=request.project_id)
    return request


async def retry(
    db: AsyncSession, request_id: int, actor: Principal, *, now: datetime
) -> KbAdrRequest:
    """The panel's Retry: a failed request goes back to pending."""
    request = await db.get(KbAdrRequest, request_id, with_for_update=True)
    if request is None:
        raise NotFound(f"no ADR request {request_id}")
    if request.state != "failed":
        raise Conflict(f"the request is {request.state}, not failed")
    request.state = "pending"
    request.attempts = 0
    request.error = None
    request.done_at = None
    # A dedupe key of its own: the earlier attempts' keys are used up.
    await enqueue(db, request.id, f"retry-{int(now.timestamp() * 1000)}")
    audit.record(
        db,
        actor,
        writes.RESOLVE,
        target=f"adr-request:{request.id}",
        payload="retry",
        detail=audit.detail(action="retry", entry=request.entry_id),
    )
    return request
