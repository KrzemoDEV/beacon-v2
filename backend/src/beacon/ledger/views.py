"""What a reader gets back from the ledger: entries as output models, read in
the caller's scope.

The REST routes (``beacon.api.ledger``), the MCP tools (``ledger/mcp_tools``)
and the knowledge search all call these, so an agent gets the same entries and
the same digest text whichever door it uses.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import projects
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.errors import Forbidden, NotFound
from beacon.hookout.contributors import ledger as ledger_hook
from beacon.ledger import append, digest, links, queries, review
from beacon.ledger.links import EntryLinks
from beacon.ledger.queries import Entry
from beacon.ledger.schema import EntryType
from beacon.models import AgentSession, Project


@dataclass(frozen=True, slots=True)
class ReadScope:
    """What a reader may see of a project's ledger.

    Only the panel user reads ``private`` entries and the hidden (retracted or
    quarantined) ones. A session, and so every model behind it, reads
    ``shared`` visible ones, whatever it asks for.
    """

    include_private: bool
    include_hidden: bool

    @classmethod
    def of(cls, principal: Principal) -> "ReadScope":
        is_human = principal.kind == "human"
        return cls(include_private=is_human, include_hidden=is_human)


async def scoped_project(db: AsyncSession, principal: Principal, slug: str | None) -> Project:
    """The project a request is about, checked against the caller's scope."""
    if slug is None:
        if principal.project_id is None:
            raise Forbidden(
                "this session belongs to no Beacon project (map its repository first)"
                if principal.kind == "session"
                else "name the project: /api/projects/{slug}/ledger/..."
            )
        project = await db.get(Project, principal.project_id)
        if project is None:
            raise NotFound("this session's project no longer exists")
    else:
        project = await projects.get_by_slug(db, slug)
    append.check_scope(principal, project)
    return project


class GitOut(BaseModel):
    repo: str | None
    branch: str | None
    commit: str | None


class ProvenanceOut(BaseModel):
    """Stamped by Beacon from the credential, never by the client."""

    actor_kind: str
    machine: str | None
    machine_id: str | None
    agent: str | None
    # What the client said; Beacon cannot check it.
    model: str | None
    session: str | None
    trust: str
    time: datetime


class EntryOut(BaseModel):
    specversion: Literal["1.0"] = "1.0"
    id: str
    seq: int
    project: str
    type: EntryType
    subject: str | None
    status: str | None
    summary: str
    body: list[dict[str, Any]]
    supersedes: list[str]
    refs: list[str]
    derived_from: list[str]
    answers: str | None
    covers_until_seq: int | None
    confidence: str | None
    valid_from: datetime | None
    valid_until: datetime | None
    git: GitOut | None
    visibility: str
    source: str
    provenance: ProvenanceOut
    expires_at: datetime | None
    # Panel only: flagged, not hidden. Agents never receive such entries.
    retracted: bool
    quarantined: bool
    # Set while ``quarantined``: the quarantine's reason, when it began, and
    # the actor kind that made it ("human" for the panel user).
    quarantined_reason: str | None
    quarantined_at: datetime | None
    quarantined_by: str | None
    # Later entries that point at this one, among those the reader may see
    # (a session never learns of a private or hidden one this way).
    retracted_by_seq: int | None
    answered_by_seqs: list[int]
    decided_by_seq: int | None


class AppendOut(EntryOut):
    # True: this id was stored before; this is the original entry.
    duplicate: bool


def entry_out(
    entry: Entry,
    slug: str,
    entry_links: EntryLinks,
    quarantine: review.QuarantineNote | None = None,
) -> EntryOut:
    git = (
        GitOut(repo=entry.git_repo, branch=entry.git_branch, commit=entry.git_commit)
        if entry.git_repo or entry.git_branch or entry.git_commit
        else None
    )
    return EntryOut(
        id=entry.id,
        seq=entry.seq,
        project=slug,
        type=entry.type,
        subject=entry.subject,
        status=entry.status,
        summary=entry.summary,
        body=entry.body,
        supersedes=entry.supersedes,
        refs=entry.refs,
        derived_from=entry.derived_from,
        answers=entry.answers,
        covers_until_seq=entry.covers_until_seq,
        confidence=entry.confidence,
        valid_from=entry.valid_from,
        valid_until=entry.valid_until,
        git=git,
        visibility=entry.visibility,
        source=entry.source,
        provenance=ProvenanceOut(
            actor_kind=entry.actor_kind,
            machine=entry.machine,
            machine_id=entry.machine_id,
            agent=entry.agent,
            model=f"client-reported:{entry.model}" if entry.model else None,
            session=entry.session_id,
            trust=entry.trust,
            time=entry.recorded_at,
        ),
        expires_at=entry.expires_at,
        retracted=entry.retracted,
        quarantined=entry.quarantined,
        quarantined_reason=quarantine.reason if quarantine else None,
        quarantined_at=quarantine.at if quarantine else None,
        quarantined_by=quarantine.by if quarantine else None,
        retracted_by_seq=entry_links.retracted_by_seq,
        answered_by_seqs=list(entry_links.answered_by_seqs),
        decided_by_seq=entry_links.decided_by_seq,
    )


async def entries_out(
    db: AsyncSession, principal: Principal, project: Project, entries: Sequence[Entry]
) -> list[EntryOut]:
    """``entries`` with their reverse links, computed under what
    ``principal`` may see, and why the quarantined ones are."""
    scope = ReadScope.of(principal)
    found = await links.reverse_links(
        db,
        project.project_id,
        entries,
        include_private=scope.include_private,
        include_hidden=scope.include_hidden,
    )
    notes = await review.quarantine_notes(
        db, project.project_id, {e.id: e for e in entries if e.quarantined}
    )
    return [
        entry_out(e, project.slug, found.get(e.id, links.NO_LINKS), notes.get(e.id))
        for e in entries
    ]


async def one_out(
    db: AsyncSession, principal: Principal, project: Project, entry: Entry
) -> EntryOut:
    [out] = await entries_out(db, principal, project, [entry])
    return out


async def search_entries(
    slug: str | None,
    q: str,
    limit: int,
    db: AsyncSession,
    principal: Principal,
) -> list[EntryOut]:
    """Full-text search in the caller's scope, best match first."""
    project = await scoped_project(db, principal, slug)
    scope = ReadScope.of(principal)
    entries = await queries.search(
        db,
        project.project_id,
        q,
        limit=limit,
        include_private=scope.include_private,
        include_hidden=scope.include_hidden,
    )
    return await entries_out(db, principal, project, entries)


async def read_digest(
    slug: str | None,
    db: AsyncSession,
    principal: Principal,
    *,
    budget_chars: int | None,
    advance: bool,
) -> digest.Digest:
    """The digest for ``principal``; the REST routes and the MCP tool both
    call this, so they always return the same text."""
    project = await scoped_project(db, principal, slug)
    readers: list[str] = []
    git_head = None
    if principal.kind == "human":
        # The panel's preview: exactly what every agent gets, without moving
        # anybody's cursor.
        budget = budget_chars or digest.CLI_DEFAULT_BUDGET
    else:
        row = await db.get_one(AgentSession, principal.session_id)
        budget = budget_chars or digest.default_budget(row.tool)
        readers = ledger_hook.consumers(row.session_id, row.machine, row.tool)
        git_head = row.git_head
    now = utcnow()
    result = await digest.build_digest(
        db,
        project,
        budget=budget,
        consumer_ids=readers,
        session_id=principal.session_id,
        git_head=git_head,
        now=now,
    )
    if advance and readers:
        # The caller commits: the REST route, or the MCP wrapper together
        # with its audit row.
        await digest.advance(db, project.project_id, readers, result.as_of_seq, now)
    return result
