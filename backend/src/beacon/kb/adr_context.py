"""What an ADR draft is written from (decision #47), and the part of it that
fits the model.

``gather`` collects the material of one accepted decision, in **pieces**
(``ai/material.py``) that are sent whole or not at all, each naming what it
is cited as:

1. **the decision itself**, always sent: the proposal (when there was one)
   and the accepted entry;
2. **the thread of its subject**: the earlier entries on the same subject
   (earlier decisions, retracted ones marked as such, questions on it and
   their answers);
3. **the work behind it** (``adr_code.ChangeTrail``): the task's brief and
   result, the pull request's title and body, the commit messages;
4. **the changed files**: path, status and +/- of each; past
   ``MAX_LISTED_FILES`` files, one line per directory instead (how many
   files, by status, and their +/- sums), at most ``MAX_DIRECTORIES``;
5. **the contract hunks**: the diffs of the files that make a project's
   contract (docs, migrations, settings, the API, ``.env.example``,
   ``openapi.json``), each whole or not at all, at most
   ``MAX_HUNK_CHARS`` together. No other file's diff is ever sent, and no
   whole file;
6. **the superseded ADR**: the text of the page of the decision this one
   replaces, when its owner shared it (``KbPage.shared_body``);
7. **what the proposing session saw**: the entries the decision refers to
   or derives from, and the session's findings around the proposal;
8. **the rest of the KB and the ledger**: entries a full-text search for the
   subject finds, passages of shared pages, the template's ``##`` headings,
   the titles of the accepted ADRs.

The ledger is read with the agents' view: ``shared`` entries only, never a
``private`` one, no quarantined entry, and a retracted one only in the
thread, marked. Every section is bounded on its own (a count and a size per
piece), so the material does not grow with the pull request.

``fit`` then decides what is sent within the model's room: the decision
always (a decision too large fails the draft), then the sections in
``ORDER``; the last goes first when the room runs short. It records what
the model may cite: the ledger entries (``seqs``) and the changed paths
(``paths``) actually sent, which ``adr_prompts.parse`` checks the answer
against.

Everything sent is untrusted outbound text (``material.outbound``,
``quoted``, ``line``): what looks like a credential is withheld, no fence
marker survives, and no line someone else wrote can pass for one of
Beacon's own. Beacon's notes say what could not be read.

**No transaction stays open across a network call**: the database is read
in one short transaction; the KB passages embed their query first and end
their search's transaction at once.
"""

import posixpath
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import secret_scan
from beacon.ai import material
from beacon.ai.client import AiClient
from beacon.ai.material import Piece
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.github.client import PrFile
from beacon.kb import adr_render, paths
from beacon.kb import knowledge as kb_knowledge
from beacon.kb.adr_code import ChangeTrail
from beacon.kb.adr_content import (
    MAX_PATH_CHARS,
    MAX_SOURCE_REF_CHARS,
    MAX_SOURCE_TITLE_CHARS,
    MAX_SOURCES,
    AdrDraftError,
    AdrSource,
)
from beacon.ledger import queries
from beacon.ledger.digest import clean
from beacon.ledger.queries import Entry, EntryFilter
from beacon.models import KbAdrRequest, KbPage, Project
from beacon.retrieval import pack

# The sections after the decision, in the order they are kept: when the
# room runs short, the last one goes first. The titles are what the model reads.
THREAD: Final = "ledger: the thread of this subject"
WORK: Final = "the work: task, pull request, commits"
FILES: Final = "the changed files"
HUNKS: Final = "the diffs of contract files"
SUPERSEDED: Final = "the ADR this decision supersedes"
SESSION: Final = "ledger: what the proposing session referred to and found"
LEDGER_HITS: Final = "ledger: entries that match the subject"
PASSAGES: Final = "KB: passages that fit the subject"
TEMPLATE: Final = "KB: the headings of the project's ADR template"
ADR_TITLES: Final = "KB: accepted ADRs"
ORDER: Final = (
    THREAD,
    WORK,
    FILES,
    HUNKS,
    SUPERSEDED,
    SESSION,
    LEDGER_HITS,
    PASSAGES,
    TEMPLATE,
    ADR_TITLES,
)

# One entry of the decision itself, and any other entry.
MAX_DECISION_ENTRY_CHARS: Final = 4_000
MAX_ENTRY_CHARS: Final = 1_500
MAX_THREAD: Final = 30
MAX_SESSION_ENTRIES: Final = 20
# The session's findings this many seqs before or after the proposal.
SESSION_WINDOW_SEQS: Final = 200
MAX_LEDGER_HITS: Final = 10
MAX_ADR_TITLES: Final = 40
# The work.
MAX_BRIEF_CHARS: Final = 3_000
MAX_RESULT_CHARS: Final = 3_000
MAX_PULL_TITLE_CHARS: Final = 240
MAX_PULL_BODY_CHARS: Final = 4_000
MAX_COMMITS: Final = 40
MAX_COMMIT_CHARS: Final = 300
# The changed files: listed one by one up to MAX_LISTED_FILES, else by directory.
MAX_LISTED_FILES: Final = 150
MAX_DIRECTORIES: Final = 150
# The contract hunks, all together.
MAX_HUNK_CHARS: Final = 12_000
MAX_SUPERSEDED_CHARS: Final = 6_000
MAX_TEMPLATE_HEADINGS: Final = 20
# Room kept for the note that says how much was left out.
CUT_NOTE_CHARS: Final = 120
# What each of Beacon's notes costs beyond its text: "- " and a line break.
NOTE_FRAMING_CHARS: Final = 3
# How a directory at the repository's root is named.
ROOT_DIRECTORY: Final = "."

# A file is part of the project's contract when a directory on its path is
# one of these, or its name is (or, for settings, starts with) one of these.
CONTRACT_DIRECTORIES: Final = frozenset({"docs", "migrations", "api", "settings"})
CONTRACT_NAMES: Final = frozenset({"config.py", ".env.example", "openapi.json"})
SETTINGS_PREFIX: Final = "settings"

TOO_SMALL: Final = (
    "the accepted decision and its proposal alone do not fit the model's context "
    "(BEACON_AI_CONTEXT_TOKENS)"
)
NO_SUPERSEDED_PAGE: Final = "the superseded decision has no ADR page yet: its text was not read"
SUPERSEDED_NOT_SHARED: Final = (
    "the ADR page of the superseded decision is not shared: its text was not read"
)
HUNKS_LEFT_OUT: Final = (
    "{} diffs of contract files were left out: they did not fit the fixed share of diffs"
)
NO_DIFF: Final = "{} contract files have no diff GitHub gives (binary or too large)"


@dataclass(frozen=True, slots=True)
class Cite:
    """What a piece is cited as. ``kind`` is an ``AdrSource`` kind, or
    ``path`` for a changed path the model may name (never listed as a
    source)."""

    kind: str
    ref: str
    title: str


PATH: Final = "path"
LEDGER: Final = "ledger"


@dataclass(frozen=True, slots=True)
class Gathered:
    """Everything a draft could send."""

    # Always sent: the proposal and the accepted entry.
    decision: tuple[Piece[Cite], ...]
    # Section title (one of ORDER) -> its pieces, the most telling first.
    sections: Mapping[str, Sequence[Piece[Cite]]]
    # Beacon's own words about what could not be read: never untrusted text.
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Fitted:
    """What is sent: the material, Beacon's notes, the sources it lists,
    and what the answer may cite."""

    material: str
    notes: tuple[str, ...]
    sources: tuple[AdrSource, ...]
    seqs: frozenset[int]
    paths: frozenset[str]


# --- gathering ----------------------------------------------------------------------------


async def gather(
    db: AsyncSession,
    settings: Settings,
    *,
    ai: AiClient,
    project_id: str,
    accepted: Entry,
    proposal: Entry | None,
    trail: ChangeTrail,
    supersedes_entry_id: str | None,
) -> Gathered:
    """The material of one draft. Call it with no transaction open; it
    leaves none open."""
    decided = [e for e in (proposal, accepted) if e is not None]
    seen = {entry.seq for entry in decided}
    notes = list(trail.notes)
    sections: dict[str, Sequence[Piece[Cite]]] = {}
    # The database's share, in one short read transaction.
    async with db.begin():
        sections[THREAD] = _entry_pieces(await _thread(db, project_id, accepted), seen)
        sections[SESSION] = _entry_pieces(
            await _session_entries(db, project_id, decided, proposal or accepted), seen
        )
        sections[LEDGER_HITS] = _entry_pieces(await _hits(db, project_id, accepted), seen)
        superseded = await _superseded(db, project_id, supersedes_entry_id)
        if isinstance(superseded, str):
            notes.append(superseded)
        else:
            sections[SUPERSEDED] = superseded
        sections[TEMPLATE] = await _template(db, project_id)
        sections[ADR_TITLES] = await _adr_titles(db, project_id)
    sections[PASSAGES] = await _passages(db, ai, settings, project_id, _wording(accepted))
    sections[WORK] = work_pieces(trail)
    sections[FILES] = file_pieces(trail.files)
    hunks, hunk_notes = hunk_pieces(trail.files)
    sections[HUNKS] = hunks
    notes.extend(hunk_notes)
    return Gathered(
        decision=tuple(_entry_piece(e, MAX_DECISION_ENTRY_CHARS) for e in decided),
        sections=sections,
        notes=tuple(notes),
    )


def _wording(accepted: Entry) -> str:
    return f"{accepted.subject or ''}\n{accepted.summary}"


# --- the ledger ---------------------------------------------------------------------------


async def _fetch(db: AsyncSession, where: str, params: dict[str, Any], limit: int) -> list[Entry]:
    """Shared entries of the permanent log matching ``where``, newest first,
    quarantined ones left out (retracted ones kept: the caller decides)."""
    sql = (
        f"SELECT * FROM ({queries.entries_sql(where, ephemeral=False)}) t "
        "WHERE NOT t.quarantined ORDER BY t.seq DESC LIMIT :limit"
    )
    values = {**params, "vis": queries.visibilities(include_private=False), "limit": limit}
    # nosemgrep: avoid-sqlalchemy-text -- fixed SQL, values bound
    rows = (await db.execute(text(sql), values)).mappings().all()
    return [Entry.from_row(row) for row in rows]


async def _thread(db: AsyncSession, project_id: str, accepted: Entry) -> list[Entry]:
    """The entries on the decision's subject, and the answers to its
    questions, recorded before it."""
    if accepted.subject is None:
        return []
    where = (
        "e.seq < :seq AND (e.subject = :subject OR e.answers IN ("
        "SELECT q.id FROM ledger q WHERE q.project_id = :pid AND q.subject = :subject "
        "AND q.type = 'question'))"
    )
    params = {"pid": project_id, "seq": accepted.seq, "subject": accepted.subject}
    return await _fetch(db, where, params, MAX_THREAD)


async def _session_entries(
    db: AsyncSession, project_id: str, decided: Sequence[Entry], proposer: Entry
) -> list[Entry]:
    """The entries the decision refers to or derives from, then the
    proposing session's findings around the proposal."""
    ids = {i.upper() for e in decided for i in (*e.refs, *e.derived_from)}
    found: list[Entry] = []
    now = utcnow()
    if ids:
        found += await queries.entries(
            db,
            project_id,
            now=now,
            filters=EntryFilter(ids=tuple(sorted(ids))),
            limit=MAX_SESSION_ENTRIES,
            include_private=False,
            include_hidden=False,
        )
    if proposer.session_id is not None:
        found += await queries.entries(
            db,
            project_id,
            now=now,
            filters=EntryFilter(
                after_seq=max(proposer.seq - SESSION_WINDOW_SEQS, 0),
                before_seq=proposer.seq + SESSION_WINDOW_SEQS,
                types=("finding",),
                session_id=proposer.session_id,
            ),
            limit=MAX_SESSION_ENTRIES,
            include_private=False,
            include_hidden=False,
            newest_first=True,
        )
    return found[:MAX_SESSION_ENTRIES]


async def _hits(db: AsyncSession, project_id: str, accepted: Entry) -> list[Entry]:
    terms = pack.text_query(_wording(accepted))
    if not terms:
        return []
    return await queries.search(
        db,
        project_id,
        terms,
        limit=MAX_LEDGER_HITS,
        include_private=False,
        include_hidden=False,
    )


def _entry_pieces(entries: Iterable[Entry], seen: set[int]) -> list[Piece[Cite]]:
    """Each entry not sent yet, a retracted one marked so."""
    out = []
    for entry in entries:
        if entry.seq in seen or entry.visibility == "private" or entry.quarantined:
            continue
        seen.add(entry.seq)
        piece = _entry_piece(entry, MAX_ENTRY_CHARS)
        if entry.retracted:
            piece = Piece(f"| retracted later:\n{piece.text}", piece.source)
        out.append(piece)
    return out


def _entry_piece(entry: Entry, max_chars: int) -> Piece[Cite]:
    return Piece(
        material.entry_text(entry, max_chars),
        Cite(LEDGER, f"#{entry.seq}", _title(entry.summary)),
    )


# --- the KB -------------------------------------------------------------------------------


async def _superseded(
    db: AsyncSession, project_id: str, entry_id: str | None
) -> list[Piece[Cite]] | str:
    """The text of the superseded decision's ADR page, or a note why not."""
    if entry_id is None:
        return []
    kb_ref = await db.scalar(
        select(KbAdrRequest.kb_ref).where(
            KbAdrRequest.project_id == project_id, KbAdrRequest.entry_id == entry_id
        )
    )
    if kb_ref is None:
        return NO_SUPERSEDED_PAGE
    page = await db.get(KbPage, kb_ref)
    if (
        page is None
        # Its folder may have been linked to another project since.
        or page.project_id != project_id
        or page.deleted_at is not None
        or not page.shared_body
    ):
        return SUPERSEDED_NOT_SHARED
    header = f"| page {material.line(page.path)} — {material.line(page.title or '')}"
    body = material.quoted(material.outbound(page.shared_body, MAX_SUPERSEDED_CHARS))
    return [Piece(f"{header}\n{body}", _kb_cite(page.path, page.title))]


async def _template(db: AsyncSession, project_id: str) -> list[Piece[Cite]]:
    """The ``##`` headings of the project's ADR template (its shared text,
    else Beacon's built-in one)."""
    kb_path = await db.scalar(select(Project.kb_path).where(Project.project_id == project_id))
    template = adr_render.BUILTIN_TEMPLATE
    if kb_path is not None:
        page_paths = set(
            await db.scalars(
                select(KbPage.path).where(
                    KbPage.project_id == project_id, KbPage.deleted_at.is_(None)
                )
            )
        )
        found = paths.find_template(page_paths, kb_path)
        if found is not None:
            shared = await db.scalar(select(KbPage.shared_body).where(KbPage.path == found))
            template = shared or template
    headings = [row.strip() for row in template.splitlines() if row.startswith("## ")]
    if not headings:
        return []
    listed = "\n".join(headings[:MAX_TEMPLATE_HEADINGS])
    return [Piece(material.quoted(material.outbound(listed)))]


async def _adr_titles(db: AsyncSession, project_id: str) -> list[Piece[Cite]]:
    adrs, _ = await kb_knowledge.pages(db, project_id)
    return [
        Piece(
            f"| page {material.line(page.path)} — {material.line(page.title or '')}",
            _kb_cite(page.path, page.title),
        )
        for page in adrs[:MAX_ADR_TITLES]
    ]


async def _passages(
    db: AsyncSession, ai: AiClient, settings: Settings, project_id: str, query: str
) -> list[Piece[Cite]]:
    # The query is embedded with no transaction open; the search's own
    # transaction is ended right after (nothing was written).
    found = await pack.passages_for(db, ai, settings, project_id, query)
    await db.commit()
    return [
        Piece(
            f"| from {material.line(passage.path)}:\n"
            + material.quoted(material.outbound(passage.text)),
            _kb_cite(passage.path, None),
        )
        for passage in found
    ]


def _kb_cite(path: str, title: str | None) -> Cite:
    return Cite("kb", clean(path, MAX_SOURCE_REF_CHARS), _title(title or path))


# --- the change ---------------------------------------------------------------------------


def work_pieces(trail: ChangeTrail) -> list[Piece[Cite]]:
    """The task, the pull request (or comparison), the commit messages."""
    out: list[Piece[Cite]] = []
    if trail.task_id is not None:
        parts = [f"| task {material.line(trail.task_title or trail.task_id)}"]
        if trail.task_brief:
            parts += ["| brief:", _text(trail.task_brief, MAX_BRIEF_CHARS)]
        if trail.task_result:
            parts += ["| result:", _text(trail.task_result, MAX_RESULT_CHARS)]
        out.append(
            Piece(
                "\n".join(parts),
                Cite("task", trail.task_id, _title(trail.task_title or trail.task_id)),
            )
        )
    change = _change_cite(trail)
    if trail.pull_number is not None:
        parts = [f"| pull request #{trail.pull_number}: {line_or_empty(trail.pull_title)}"]
        if trail.pull_body:
            parts.append(_text(trail.pull_body, MAX_PULL_BODY_CHARS))
        out.append(Piece("\n".join(parts), change))
    elif change is not None:
        out.append(Piece(f"| comparison {material.line(change.ref)}", change))
    for message in trail.commits[-MAX_COMMITS:]:
        out.append(Piece(f"| commit:\n{_text(message, MAX_COMMIT_CHARS)}"))
    return out


def line_or_empty(value: str | None) -> str:
    return material.line(value or "", MAX_PULL_TITLE_CHARS)


def _change_cite(trail: ChangeTrail) -> Cite | None:
    if trail.repo is None:
        return None
    if trail.pull_number is not None:
        ref = f"{trail.repo}#{trail.pull_number}"
        return Cite("pull", clean(ref, MAX_SOURCE_REF_CHARS), _title(trail.pull_title or ref))
    if trail.base is not None and trail.head is not None:
        ref = f"{trail.repo} {trail.base}...{trail.head}"
        return Cite("compare", clean(ref, MAX_SOURCE_REF_CHARS), _title(ref))
    return None


def path_key(path: str) -> str:
    """A changed path as the model reads it, and may name it back."""
    return material.line(path, MAX_PATH_CHARS)


def file_pieces(files: Sequence[PrFile]) -> list[Piece[Cite]]:
    """One line per changed file; past MAX_LISTED_FILES, one per directory
    (the busiest first), at most MAX_DIRECTORIES and a line for the rest."""
    if len(files) <= MAX_LISTED_FILES:
        return [_file_piece(f) for f in files]
    by_directory: dict[str, list[PrFile]] = {}
    for f in files:
        directory = posixpath.dirname(f.path) or ROOT_DIRECTORY
        by_directory.setdefault(directory, []).append(f)
    ranked = sorted(by_directory.items(), key=lambda item: (-len(item[1]), item[0]))
    out = [_directory_piece(d, members) for d, members in ranked[:MAX_DIRECTORIES]]
    rest = ranked[MAX_DIRECTORIES:]
    if rest:
        count = sum(len(members) for _, members in rest)
        out.append(Piece(f"| and {count} more files in {len(rest)} more directories"))
    return out


def _file_piece(f: PrFile) -> Piece[Cite]:
    key = path_key(f.path)
    renamed = f" (from {material.line(f.previous_path)})" if f.previous_path else ""
    return Piece(
        f"| file {key}{renamed} · {material.line(f.status, 20)} +{f.additions} -{f.deletions}",
        Cite(PATH, key, key),
    )


def _directory_piece(directory: str, members: Sequence[PrFile]) -> Piece[Cite]:
    key = path_key(directory)
    statuses: dict[str, int] = {}
    for f in members:
        statuses[f.status] = statuses.get(f.status, 0) + 1
    by_status = ", ".join(
        f"{material.line(status, 20)} {count}" for status, count in sorted(statuses.items())
    )
    added = sum(f.additions for f in members)
    deleted = sum(f.deletions for f in members)
    return Piece(
        f"| directory {key}/ · {len(members)} files ({by_status}) +{added} -{deleted}",
        Cite(PATH, key, key),
    )


def is_contract(path: str) -> bool:
    """Whether a change to ``path`` changes the project's contract."""
    *directories, name = path.split("/")
    return (
        any(d in CONTRACT_DIRECTORIES for d in directories)
        or name in CONTRACT_NAMES
        or name.startswith(SETTINGS_PREFIX)
    )


def hunk_pieces(files: Sequence[PrFile]) -> tuple[list[Piece[Cite]], list[str]]:
    """The whole diff of each contract file while MAX_HUNK_CHARS lasts (a
    diff too large is skipped, a smaller later one may fit), and notes."""
    out: list[Piece[Cite]] = []
    left = MAX_HUNK_CHARS
    skipped = 0
    no_diff = 0
    for f in files:
        if not is_contract(f.path):
            continue
        if f.patch is None:
            no_diff += 1
            continue
        key = path_key(f.path)
        piece = Piece(
            f"| diff of {key}:\n{material.quoted(material.outbound(f.patch))}",
            Cite(PATH, key, key),
        )
        if len(piece.text) + 1 > left:
            skipped += 1
            continue
        left -= len(piece.text) + 1
        out.append(piece)
    notes = []
    if skipped:
        notes.append(HUNKS_LEFT_OUT.format(skipped))
    if no_diff:
        notes.append(NO_DIFF.format(no_diff))
    return out, notes


# --- fitting ------------------------------------------------------------------------------


def fit(gathered: Gathered, room: int) -> Fitted:
    """What of ``gathered`` is sent within ``room`` characters (the material
    and Beacon's notes together).

    Raises:
        AdrDraftError: the decision alone does not fit (``TOO_SMALL``).
    """
    notes = list(gathered.notes)
    left = room - CUT_NOTE_CHARS - sum(len(note) + NOTE_FRAMING_CHARS for note in notes)
    packed = material.pack(gathered.decision, gathered.sections, ORDER, left)
    if packed is None:
        raise AdrDraftError(TOO_SMALL)
    if packed.no_room:
        notes.append(cut_note(packed.no_room))
    seqs = frozenset(int(c.ref[1:]) for c in packed.sources if c.kind == LEDGER)
    sent_paths = frozenset(c.ref for c in packed.sources if c.kind == PATH)
    sources = tuple(
        AdrSource.model_validate({"kind": c.kind, "ref": c.ref, "title": c.title})
        for c in packed.sources
        if c.kind != PATH
    )[:MAX_SOURCES]
    return Fitted(
        material="\n".join(packed.lines),
        notes=tuple(notes),
        sources=sources,
        seqs=seqs,
        paths=sent_paths,
    )


def cut_note(left_out: int) -> str:
    return f"{left_out} more items of context did not fit the model's context and were left out."


# --- text helpers -------------------------------------------------------------------------


def _text(value: str, limit: int) -> str:
    return material.quoted(material.outbound(value, limit))


def _title(value: str) -> str:
    """A source's title: one line, no secret, short enough to store."""
    return clean(secret_scan.redact(value), MAX_SOURCE_TITLE_CHARS)
