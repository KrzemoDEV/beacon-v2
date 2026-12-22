"""An ADR page's name and text (ADR-042 §3), with no database or KB access:
the next free number and the naming style of a project's decisions, and the
page rendered from the project's template (see ``adr`` for the job).

A page is rendered from what the ledger holds (``content_of``) or from the
operator's reviewed draft (``content_from_draft``, decision #47). Either way
every untrusted string goes through ``sanitize``: a model's text is no more
trusted than an agent's, so ``[[links]]``, ``${...}``, ``#tags`` and
``space-lua`` fences stay inert. The template's sections are found by
heading aliases (``SECTION_ALIASES``: "Considered options" is the options
section too); a heading Beacon does not know is kept as the template has
it. A draft's title names the page (slug and H1) and the front matter says
which model drafted it (``drafted-by``). ``## Ledger entries`` is Beacon's
own list either way.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from beacon.kb import frontmatter, paths, sanitize
from beacon.kb.adr_content import AdrDraftContent
from beacon.kb.render_digest import ADR_TAG, BASE_TAG
from beacon.ledger.queries import Entry

MARKER = "beacon-entry"
# Front matter key naming the model that drafted the page.
DRAFTED_BY: Final = "drafted-by"

# Template ``## `` headings (lower-case) -> the section Beacon fills.
SECTION_ALIASES: Final = {
    "context": "context",
    "options considered": "options",
    "considered options": "options",
    "alternatives": "options",
    "decision": "decision",
    "decision outcome": "decision",
    "consequences": "consequences",
    "open questions": "open_questions",
}


def _with_tags(existing: object) -> list[str]:
    """The template's own tags (a list or one string), then ours, no repeats."""
    if isinstance(existing, str):
        kept = [existing]
    elif isinstance(existing, list):
        kept = [str(t) for t in existing]
    else:
        kept = []
    return kept + [t for t in (BASE_TAG, ADR_TAG) if t not in kept]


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

log = logging.getLogger(__name__)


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
    """What Beacon knows about the decision, already made inert. The draft
    fields are None for a page rendered from the ledger alone: their
    sections stay as the template has them."""

    title: str
    context: str
    decision: str
    ledger_lines: tuple[str, ...]
    entry_id: str
    options: str | None = None
    consequences: str | None = None
    open_questions: str | None = None
    # The model that wrote the draft (``drafted-by``).
    drafted_by: str | None = None

    def sections(self) -> dict[str, str]:
        """Section key (``SECTION_ALIASES``' values) -> its text, for the
        sections this content fills."""
        filled = {
            "context": self.context,
            "decision": self.decision,
            "options": self.options,
            "consequences": self.consequences,
            "open_questions": self.open_questions,
        }
        return {key: text for key, text in filled.items() if text is not None}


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
    page_meta["tags"] = _with_tags(page_meta.get("tags"))
    page_meta[MARKER] = content.entry_id
    if content.drafted_by is not None:
        page_meta[DRAFTED_BY] = sanitize.link_alias(content.drafted_by, 120)

    body = _TODAY.sub(replacements["today"], body)
    body = _ADR_TOKEN.sub(adr, body)
    body = body.replace("|^|", plain_title)
    body = _PLACEHOLDER.sub(plain_title, body)
    body = _STATUS_LINE.sub(
        lambda m: f"{m.group(1)}**Status: accepted** (in Beacon, {today.isoformat()}).", body
    )
    if not re.search(r"^# ", body, re.MULTILINE):
        body = f"# {adr}: {plain_title}\n\n{body.lstrip()}"

    if content.drafted_by is None:
        text = _fill_template_sections(body, content)
    else:
        text = _fill_draft_sections(body, content)
    text += "\n\n## Ledger entries\n" + "\n".join(content.ledger_lines) + "\n"
    return f"---\n{frontmatter.dumps(page_meta)}---\n{text}"


def _fill_template_sections(body: str, content: AdrContent) -> str:
    """From the ledger alone: every ``## Context`` and ``## Decision``
    heading gets the text, nothing else is touched."""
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
    return "\n".join(out).rstrip()


# The heading of a draft section the template lacks.
_APPENDED_HEADINGS: Final = {
    "context": "Context",
    "options": "Options considered",
    "decision": "Decision",
    "consequences": "Consequences",
    "open_questions": "Open questions",
}


def _fill_draft_sections(body: str, content: AdrContent) -> str:
    """From a draft: sections found by ``SECTION_ALIASES``, the first
    heading of each gets the text (a repeat is kept as it is); a section the
    template has no heading for is appended, never dropped."""
    filled = content.sections()
    out: list[str] = []
    used: set[str] = set()
    for heading, lines in _sections(body):
        if heading is not None:
            out.append(heading)
            key = SECTION_ALIASES.get(heading[3:].strip().lower())
            if key in filled and key not in used:
                used.add(key)
                out += ["", filled[key], ""]
                continue
        out += lines
    text = "\n".join(out).rstrip()
    for key, title in _APPENDED_HEADINGS.items():
        if key in filled and key not in used:
            text += f"\n\n## {title}\n\n{filled[key]}"
    return text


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


def _bullets(items: list[str], prefix: str = "") -> list[str]:
    return [f"- {prefix}{sanitize.inline(item, 400)}" for item in items]


def content_from_draft(
    accepted: Entry,
    proposal: Entry | None,
    drafted: AdrDraftContent,
    model: str,
    today: date,
    panel_url: str | None,
    slug_: str,
    supersedes_ref: str | None = None,
) -> AdrContent:
    """The page's content from the operator's reviewed draft. Every field
    the model (or the operator) wrote goes through ``sanitize``; Beacon's
    own lines (who accepted, what it supersedes, the ledger list) are the
    same as from the ledger."""
    base = content_of(accepted, proposal, today, panel_url, slug_, supersedes_ref)
    context = sanitize.block(drafted.context)
    if drafted.cited_seqs:
        cited = ", ".join(str(seq) for seq in drafted.cited_seqs)
        context += f"\n\nLedger entries this rests on: {cited}."
    if drafted.paths:
        context += "\n\nChanged files it names:\n" + "\n".join(_bullets(drafted.paths))
    decision = sanitize.block(drafted.decision)
    decision += (
        f"\n\nAccepted in Beacon by the panel user on {today.isoformat()}; "
        f"drafted by {sanitize.inline(model, 120)} and reviewed by the operator."
    )
    if supersedes_ref is not None:
        decision += f"\n\n{supersedes_line(supersedes_ref)}"
    options: list[str] = []
    for option in drafted.options:
        chosen = " (chosen)" if option.chosen else ""
        options.append(f"### {sanitize.inline(option.name, 160)}{chosen}")
        options += _bullets(option.pros, "Pro: ") + _bullets(option.cons, "Con: ")
        options.append("")
    consequences = _bullets(drafted.consequences.positive, "Positive: ") + _bullets(
        drafted.consequences.negative, "Negative: "
    )
    return AdrContent(
        title=drafted.title,
        context=context.strip(),
        decision=decision,
        ledger_lines=base.ledger_lines,
        entry_id=accepted.id,
        options="\n".join(options).strip() or "_None recorded._",
        consequences="\n".join(consequences) or "_None recorded._",
        open_questions="\n".join(_bullets(drafted.open_questions)) or None,
        drafted_by=model,
    )
