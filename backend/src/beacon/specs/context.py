"""What a spec generation reads, and the part of it that fits the model.

``gather`` collects the context of one generation, in **pieces** that are
sent whole or not at all, each naming the source the spec lists for it:

* **the task**: its title, brief and acceptance criteria (the text the job
  carries; the criteria numbered as the board numbers them);
* **the ledger**, through ``ledger.queries`` with the agents' view: only
  ``shared`` entries, never a ``private`` one, and no retracted entry or
  entry of a quarantined source. The accepted decisions and conventions, the
  open proposals and questions, and the entries a full-text search for the
  task's words finds;
* **the KB**: the passages of shared pages that fit the task
  (``retrieval.pack.passages_for``, as a task's knowledge pack) and the titles
  of the accepted ADRs and canonical pages (``kb.knowledge.pages``, as the
  hook's project knowledge);
* **the repository** the task's work lands in, at the head of its base
  branch (owner decision D5: whole files, whichever model): the files the
  task names, their tests and the files that import them
  (``review_model.related``), the files whose path holds the task's words,
  and the list of paths. A file the secret scanner finds anything in (a
  private key, a credential) is never sent, not even in part.

A project without GitHub, a task without a repository, a branch GitHub does
not know: the spec is written without code, and Beacon's note tells the
model so (``Gathered.notes``). It never fails a generation.

**No transaction stays open across a network call.** The database's share
is read in one short transaction that ends before anything goes out; the
KB passages embed the query first and end the search's transaction right
after; GitHub and the model are called with none open.

``fit`` then decides what is sent: the task always (a task too large for the
model's context fails the spec), then the sections in ``ORDER``, piece by
piece, while they fit. The end of ``ORDER`` is what goes first when the room
runs short; a piece too large is skipped, and a smaller one after it may
still fit. Each section names at most its share of the sources
(``SOURCES_PER_SECTION``), and the shares with the task's own two fit what a
spec can list (``MAX_SOURCES``), so the ledger can never crowd the code and
the KB out. Only the sources of pieces actually sent are recorded. The model
is told how many pieces were left out, and why.

Everything sent is untrusted, outbound text: what looks like a credential
is withheld (``secret_scan.redact``), every ``<<`` is broken up
(``fence.escape``), and the layout keeps Beacon's lines apart from what
others wrote. A section starts with ``=== <title> ===``. Beacon's own lines
start with ``| `` and a word: a ledger entry's header ``| [#<seq> ...]``, a
file's ``| file: <path>``, a passage's ``| from <page>:``, a page's
``| page <path> — <title>``. Every line someone else wrote starts with
``|   `` (indented), or with its line number and ``| `` in a file of code.
So no text can pass for a section, an entry or a file of its own.
"""

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import secret_scan
from beacon.ai import fence
from beacon.ai.client import AiClient
from beacon.board.branches import DEFAULT_BASE_BRANCH
from beacon.config import Settings
from beacon.domain import criteria
from beacon.github.client import GitHubClient, GitHubError
from beacon.github.snapshot import snapshot
from beacon.ingest.redaction import cut
from beacon.kb import knowledge as kb_knowledge
from beacon.ledger import queries
from beacon.ledger.digest import clean
from beacon.ledger.queries import Entry
from beacon.models import KbPage, ProjectRepo, Task
from beacon.retrieval import pack
from beacon.review_model import related
from beacon.specs.content import (
    MAX_SOURCE_REF_CHARS,
    MAX_SOURCE_TITLE_CHARS,
    MAX_SOURCES,
    Source,
    SpecGenerationError,
)

log = logging.getLogger(__name__)

# The sections, in the order they are kept: when the room runs short, the
# last one goes first. The titles are what the model reads.
DECISIONS: Final = "ledger: accepted decisions and conventions"
NAMED_FILES: Final = "code: the files the task names"
OPEN_ITEMS: Final = "ledger: open proposals and questions"
PASSAGES: Final = "KB: passages that fit the task"
LEDGER_HITS: Final = "ledger: entries that match the task"
KB_PAGES: Final = "KB: accepted decisions and canonical pages"
RELATED_FILES: Final = "code: related files"
TREE: Final = "code: the paths of the repository"
ORDER: Final = (
    DECISIONS,
    NAMED_FILES,
    OPEN_ITEMS,
    PASSAGES,
    LEDGER_HITS,
    KB_PAGES,
    RELATED_FILES,
    TREE,
)
# How many sources each section may name. With the task's own two (the
# brief, the criteria) they add up to at most MAX_SOURCES: an early section
# (the ledger) cannot use up the list a later one (the code, the KB) needs.
SOURCES_PER_SECTION: Final[Mapping[str, int]] = {
    DECISIONS: 12,
    NAMED_FILES: 6,
    OPEN_ITEMS: 8,
    # The knowledge pack's own most (retrieval.pack.MAX_PASSAGES).
    PASSAGES: 3,
    LEDGER_HITS: 6,
    KB_PAGES: 5,
    RELATED_FILES: 8,
    # Paths name no source.
    TREE: 0,
}
# The prefix of a line someone else wrote (Beacon's own lines start "| " and a word).
TEXT_PREFIX: Final = "|   "

# One ledger entry, its text parts included.
MAX_ENTRY_CHARS: Final = 1_500
MAX_OPEN_ITEMS: Final = 50
MAX_LEDGER_HITS: Final = 20
MAX_NAMED_FILES: Final = 10
# A file name that more files share than this names none of them.
MAX_FILES_PER_NAME: Final = 3
MAX_TESTS_PER_FILE: Final = 2
MAX_USAGES_PER_FILE: Final = 3
MAX_PATH_HITS: Final = 8
MAX_RELATED_FILES: Final = 12
# Shorter words of the task ("fix", "add", "test") are in too many paths.
MIN_PATH_TERM_CHARS: Final = 5
# Room kept for the two notes that say how much was left out, and why.
CUT_NOTES_CHARS: Final = 240
# What each of Beacon's notes costs beyond its text: "- " and a line break.
NOTE_FRAMING_CHARS: Final = 3
# A path on a line of its own (the snapshot keeps none longer than 400).
MAX_PATH_LINE_CHARS: Final = 400

TOO_SMALL: Final = (
    "the task's title, brief and acceptance criteria alone do not fit the model's context "
    "(BEACON_AI_CONTEXT_TOKENS)"
)
NO_CODE: Final = (
    "The repository was not read: {}. Plan without it, and say in open_questions what you "
    "would have checked in the code."
)
GITHUB_OFF: Final = "the GitHub link is off"
NO_REPOSITORY: Final = "the task has no repository"
SEVERAL_REPOSITORIES: Final = "the project has several repositories and a draft names none"
NO_BRANCH: Final = "its base branch is not on GitHub"
UNREADABLE: Final = "GitHub did not give it"
WITHHELD: Final = "{} files were withheld: they look like they hold a secret."

# A word of a path as the task may write it: "src/app.py", "./x.ts", "app.py".
_PATH_WORD: Final = re.compile(r"[\w./-]+")


@dataclass(frozen=True, slots=True)
class SpecInputs:
    """What a generation is asked to plan: the text the request named (the
    task's, or the New task dialog's for a draft) and where it belongs."""

    spec_id: str
    # None for a draft.
    task_id: str | None
    project_id: str | None
    model: str
    title: str
    brief: str
    acceptance: str | None


@dataclass(frozen=True, slots=True)
class Piece:
    """One unit of context, sent whole or not at all. ``text`` is ready to
    send; ``source`` is what the spec lists when it is sent (None: a piece
    that names no source, such as one path of the repository's list)."""

    text: str
    source: Source | None = None


@dataclass(frozen=True, slots=True)
class Gathered:
    """Everything a generation could send."""

    # Always sent.
    task: tuple[Piece, ...]
    # Section title (one of ORDER) -> its pieces, the most telling first.
    sections: Mapping[str, Sequence[Piece]]
    # Beacon's own words about what could not be read: never untrusted text.
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Fitted:
    """What is sent: the material (fenced by the prompt), Beacon's notes,
    and the sources of what the material holds."""

    material: str
    notes: tuple[str, ...]
    sources: tuple[Source, ...]


# --- gathering ----------------------------------------------------------------------------


async def gather(
    db: AsyncSession,
    inputs: SpecInputs,
    settings: Settings,
    *,
    ai: AiClient,
    github: GitHubClient,
) -> Gathered:
    """The context of one generation. Call it with no transaction open; it
    leaves none open."""
    query = pack.task_query(inputs.title, inputs.brief)
    sections: dict[str, Sequence[Piece]] = {}
    # The database's share, in one short read transaction (begin() commits
    # it at the end of the block; nothing is written).
    async with db.begin():
        repository = await _repository_of(db, inputs)
        if inputs.project_id is not None:
            sections.update(await _ledger(db, inputs.project_id, query))
            sections[KB_PAGES] = await _kb_pages(db, inputs.project_id)
    if inputs.project_id is not None:
        sections[PASSAGES] = await _passages(db, ai, settings, inputs.project_id, query)
    wording = "\n".join([inputs.title, inputs.brief, inputs.acceptance or ""])
    notes: list[str] = []
    try:
        code = await _code(github, settings, repository, wording)
    except _NoCode as exc:
        notes.append(NO_CODE.format(exc))
    else:
        sections.update(code.sections)
        if code.withheld:
            notes.append(WITHHELD.format(code.withheld))
    return Gathered(task=_task(inputs), sections=sections, notes=tuple(notes))


def _task(inputs: SpecInputs) -> tuple[Piece, ...]:
    pieces = [
        Piece(f"=== title ===\n{_quoted(_outbound(inputs.title))}"),
        Piece(
            f"=== brief ===\n{_quoted(_outbound(inputs.brief))}",
            Source(kind="brief", ref="", title="the brief"),
        ),
    ]
    acceptance = (inputs.acceptance or "").strip()
    if acceptance:
        count = len(criteria.parse(acceptance))
        # Numbered as the board numbers them: "- [2] a 400 is not retried".
        text = criteria.numbered(acceptance) if count else acceptance
        pieces.append(
            Piece(
                f"=== acceptance criteria ===\n{_quoted(_outbound(text))}",
                Source(kind="criteria", ref=str(count), title="acceptance criteria"),
            )
        )
    return tuple(pieces)


# --- the ledger and the KB ----------------------------------------------------------------


async def _ledger(db: AsyncSession, project_id: str, query: str) -> dict[str, list[Piece]]:
    """The entries of the agents' view, each in one section only."""
    view = await queries.current(db, project_id, include_private=False)
    accepted = sorted((i.accepted for i in view if i.accepted is not None), key=_newest_first)
    pending = [item.pending for item in view if item.pending is not None]
    questions = await queries.open_questions(
        db, project_id, include_private=False, limit=MAX_OPEN_ITEMS
    )
    open_items = sorted([*pending, *questions], key=_newest_first)[:MAX_OPEN_ITEMS]
    # Any of the task's longer words ("a or b or c"), as the knowledge pack
    # searches: all of a whole brief's words would match no entry.
    terms = pack.text_query(query)
    hits = (
        await queries.search(
            db,
            project_id,
            terms,
            limit=MAX_LEDGER_HITS,
            include_private=False,
            include_hidden=False,
        )
        if terms
        else []
    )
    seen: set[int] = set()

    def pieces(entries: Iterable[Entry]) -> list[Piece]:
        out = []
        for entry in entries:
            if entry.seq not in seen:
                seen.add(entry.seq)
                out.append(_entry_piece(entry))
        return out

    return {
        DECISIONS: pieces(accepted),
        OPEN_ITEMS: pieces(open_items),
        LEDGER_HITS: pieces(hits),
    }


def _newest_first(entry: Entry) -> int:
    return -entry.seq


def _entry_piece(entry: Entry) -> Piece:
    """The entry's header on a line of Beacon's own (``| [#12 ...]``); its
    text parts below it, indented like everything else someone wrote, so a
    body line shaped like a header stays part of this entry."""
    kind = f"{entry.type}/{entry.status}" if entry.status else entry.type
    subject = f" {_line(entry.subject, 120)}:" if entry.subject else ""
    header = f"| [#{entry.seq} {kind} · trust={entry.trust}]{subject} {_line(entry.summary)}"
    body = "\n".join(str(p.get("text", "")) for p in entry.body if p.get("kind") == "text")
    text = header
    if body.strip():
        text += "\n" + _quoted(_outbound(body, max(MAX_ENTRY_CHARS - len(header), 1)))
    return Piece(text, Source(kind="ledger", ref=f"#{entry.seq}", title=_title(entry.summary)))


async def _kb_pages(db: AsyncSession, project_id: str) -> list[Piece]:
    adrs, canonical = await kb_knowledge.pages(db, project_id)
    return [
        Piece(
            f"| page {_line(page.path)} — {_line(page.title or '')}",
            _kb_source(page.path, page.title),
        )
        for page in [*adrs, *canonical]
    ]


async def _passages(
    db: AsyncSession, ai: AiClient, settings: Settings, project_id: str, query: str
) -> list[Piece]:
    # The query is embedded first, with no transaction open; the search
    # then reads in a transaction of its own, ended below.
    found = await pack.passages_for(db, ai, settings, project_id, query)
    titles: dict[str, str | None] = {}
    if found:
        rows = await db.execute(
            select(KbPage.path, KbPage.title).where(KbPage.path.in_({p.path for p in found}))
        )
        titles = {path: title for path, title in rows}
    # Nothing was written: this only ends the read before GitHub and the
    # model are called.
    await db.commit()
    return [
        Piece(
            f"| from {_line(passage.path)}:\n{_quoted(_outbound(passage.text))}",
            _kb_source(passage.path, titles.get(passage.path)),
        )
        for passage in found
    ]


def _kb_source(path: str, title: str | None) -> Source:
    # The path is the page's name in the KB, which others write: one line.
    ref = clean(path, MAX_SOURCE_REF_CHARS)
    return Source(kind="kb", ref=ref, title=_title(title or path))


# --- the repository -----------------------------------------------------------------------


class _NoCode(Exception):
    """The repository is not read; the message says why, in Beacon's words."""


@dataclass(frozen=True, slots=True)
class _Repository:
    repo: str
    branch: str


@dataclass(frozen=True, slots=True)
class Code:
    """What a generation sends of the repository."""

    # NAMED_FILES, RELATED_FILES and TREE.
    sections: dict[str, list[Piece]] = field(default_factory=dict)
    # Files that would have been sent but hold what looks like a secret.
    withheld: int = 0


async def _repository_of(db: AsyncSession, inputs: SpecInputs) -> _Repository | str:
    """Where the task's work lands, or why there is no such place: a task's
    own repository and base branch; for a draft, its project's repository
    (when it has exactly one) at the default base branch."""
    if inputs.task_id is not None:
        row = (
            await db.execute(
                select(Task.repo, Task.base_branch).where(Task.task_id == inputs.task_id)
            )
        ).one_or_none()
        if row is None or row.repo is None or row.base_branch is None:
            return NO_REPOSITORY
        return _Repository(row.repo, row.base_branch)
    if inputs.project_id is None:
        return NO_REPOSITORY
    repos = list(
        await db.scalars(
            select(ProjectRepo.remote_url_normalized)
            .where(ProjectRepo.project_id == inputs.project_id)
            .order_by(ProjectRepo.remote_url_normalized)
            .limit(2)
        )
    )
    if not repos:
        return NO_REPOSITORY
    if len(repos) > 1:
        return SEVERAL_REPOSITORIES
    return _Repository(repos[0], DEFAULT_BASE_BRANCH)


async def _code(
    github: GitHubClient, settings: Settings, repository: _Repository | str, wording: str
) -> Code:
    """The repository's share of the context.

    Raises:
        _NoCode: the repository is not read (and why).
    """
    if not settings.github_enabled:
        raise _NoCode(GITHUB_OFF)
    if isinstance(repository, str):
        raise _NoCode(repository)
    try:
        head = await github.branch_head(repository.repo, repository.branch)
        if head is None:
            raise _NoCode(NO_BRANCH)
        files = (await snapshot(github, repository.repo, head)).files
    except GitHubError as exc:
        # GitHubUnavailable is one too. The message is Beacon's own (see
        # github/client.py); the model and the panel get only UNREADABLE.
        log.warning("spec: the repository %s could not be read: %s", repository.repo, exc)
        raise _NoCode(UNREADABLE) from None
    # A whole repository is searched and scanned: off the event loop.
    return await asyncio.to_thread(pick_code, files, wording)


def pick_code(files: Mapping[str, str], wording: str) -> Code:
    """What to send of ``files`` (``{path: text}``) for a task worded
    ``wording``: the files it names, the related files, every path."""
    named = _named_paths(files, wording)
    withheld = 0

    def sendable(paths: Iterable[str]) -> list[Piece]:
        nonlocal withheld
        out = []
        for path in paths:
            # The outbound rules hold the private-key rules too
            # (review_model.context.holds_private_key): one scan covers both.
            if secret_scan.scan([files[path]]) is not None:
                withheld += 1
                continue
            out.append(_file_piece(path, files[path]))
        return out

    sections = {
        NAMED_FILES: sendable(named),
        RELATED_FILES: sendable(_related_paths(files, named, wording)),
        TREE: [Piece(f"{TEXT_PREFIX}{_line(path, MAX_PATH_LINE_CHARS)}") for path in sorted(files)],
    }
    return Code(sections=sections, withheld=withheld)


def _named_paths(files: Mapping[str, str], wording: str) -> list[str]:
    """The files ``wording`` names, by their whole path or by the end of it
    ("webhooks/sender.py", "sender.py") when few files end that way, in the
    order the text names them."""
    by_name: dict[str, list[str]] = {}
    for path in files:
        by_name.setdefault(path.rpartition("/")[2], []).append(path)
    found: dict[str, None] = {}
    for word in _PATH_WORD.findall(wording):
        word = word.rstrip(".").removeprefix("./")
        if word in files:
            found.setdefault(word)
            continue
        name = word.rpartition("/")[2]
        # Only a name with an extension: plain words name no file.
        if "." not in name.strip("."):
            continue
        candidates = [p for p in by_name.get(name, []) if p == word or p.endswith(f"/{word}")]
        if len(candidates) <= MAX_FILES_PER_NAME:
            for path in sorted(candidates):
                found.setdefault(path)
    return list(found)[:MAX_NAMED_FILES]


def _related_paths(files: Mapping[str, str], named: list[str], wording: str) -> list[str]:
    """The tests and users of the named files, then the files whose path
    holds the task's words; none of them named."""
    taken = set(named)
    out: list[str] = []

    def take(path: str) -> None:
        if path not in taken:
            taken.add(path)
            out.append(path)

    for path in named:
        subject = related.subject_of(path, ())
        for test in related.find_tests(subject, (), files)[:MAX_TESTS_PER_FILE]:
            take(test)
        for usage in related.find_usages(subject, files, taken)[:MAX_USAGES_PER_FILE]:
            take(usage.path)
    for path in _path_hits(files, wording):
        take(path)
    return out[:MAX_RELATED_FILES]


def _path_hits(files: Mapping[str, str], wording: str) -> list[str]:
    """The paths that hold most of the task's longer words."""
    terms = [
        term
        for term in pack.text_query(wording).split(" or ")
        if len(term) >= MIN_PATH_TERM_CHARS and term not in related.STOP_WORDS
    ]
    scored = [(sum(term in path.lower() for term in terms), path) for path in files]
    ranked = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], len(s[1]), s[1]))
    return [path for _, path in ranked[:MAX_PATH_HITS]]


def _file_piece(path: str, text: str) -> Piece:
    numbered = "\n".join(f"{n}| {line}" for n, line in enumerate(text.splitlines(), start=1))
    return Piece(
        f"| file: {_line(path, MAX_PATH_LINE_CHARS)}\n{fence.escape(numbered)}",
        Source(
            kind="code",
            ref=cut(path, MAX_SOURCE_REF_CHARS),
            title=cut(path, MAX_SOURCE_TITLE_CHARS),
        ),
    )


# --- fitting ------------------------------------------------------------------------------


def fit(gathered: Gathered, room: int) -> Fitted:
    """What of ``gathered`` is sent within ``room`` characters (the material
    and Beacon's notes together).

    Raises:
        SpecGenerationError: the task alone does not fit (``TOO_SMALL``).
    """
    notes = list(gathered.notes)
    left = room - CUT_NOTES_CHARS - sum(len(note) + NOTE_FRAMING_CHARS for note in notes)
    lines: list[str] = []
    sources: dict[Source, None] = {}
    for piece in gathered.task:
        left -= len(piece.text) + 1
        lines.append(piece.text)
        if piece.source is not None:
            sources.setdefault(piece.source)
    if left < 0:
        raise SpecGenerationError(TOO_SMALL)
    no_room = 0
    over_share = 0
    for title in ORDER:
        header: str | None = f"=== {title} ==="
        share = SOURCES_PER_SECTION[title]
        for piece in gathered.sections.get(title, ()):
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
                share -= 1
    if no_room:
        notes.append(cut_note(no_room))
    if over_share:
        notes.append(cap_note(over_share))
    return Fitted(material="\n".join(lines), notes=tuple(notes), sources=tuple(sources))


def cut_note(left_out: int) -> str:
    return f"{left_out} more items of context did not fit the model's context and were left out."


def cap_note(left_out: int) -> str:
    return (
        f"{left_out} more items were left out: a spec names at most {MAX_SOURCES} sources, "
        "a fixed share of them per section."
    )


# --- text helpers -------------------------------------------------------------------------


def _outbound(text: str, limit: int | None = None) -> str:
    """``text`` as it may leave Beacon: what looks like a credential
    withheld (before any cut, so a secret cannot slip past it), at most
    ``limit`` characters, no fence marker in it."""
    text = secret_scan.redact(text).strip()
    if limit is not None:
        text = cut(text, limit)
    return fence.escape(text)


def _quoted(text: str) -> str:
    """Every line of ``text`` indented behind "|": no line of it can pass for
    a line of Beacon's own (an entry's header, a file's, a section's)."""
    return "\n".join(f"{TEXT_PREFIX}{line}" for line in text.splitlines()) or TEXT_PREFIX


def _line(text: str, limit: int = 240) -> str:
    """Untrusted ``text`` for one of Beacon's own lines: one line, no
    control characters, no secret, no fence marker, at most ``limit``."""
    return fence.escape(clean(secret_scan.redact(text), limit))


def _title(text: str) -> str:
    """A source's title: one line, no secret, short enough to store."""
    return clean(secret_scan.redact(text), MAX_SOURCE_TITLE_CHARS)
