"""Projects: the services behind the project API, and the lifecycle listeners.

A project owns repositories (normalised git remotes). A session belongs to a
project when its remote belongs to that project; the mapping is stored on
the session (``sessions.project_id``) and kept up to date in both directions:
an event carrying a known remote sets it, and adding or removing a repo
backfills or clears it for sessions already seen. Beacon keeps only sessions
of a project (ingest drops the first event of any other), so the repos that
sent such events are remembered in ``seen_remotes`` (``record_seen_remote``).

Every function takes the acting ``Principal``, writes one audit row, and
never commits: the caller (an HTTP route today, a chat action later) owns
the transaction, so the change, its audit row and any listener's writes
commit together or not at all.

**Listeners.** Other packages need to react when a project is created,
archived, restored or deleted (the agent ledger creates and drops its
per-project partitions). They register with the decorators below and run
inside the same transaction; a listener that raises rolls the whole change
back.

**Locks.** Create and delete run partition DDL, which locks ``projects`` and
``ledger`` as whole tables. Delete first takes the row locks its cascade
needs (the order of every other writer: rows first, tables last), and both
wait for a lock at most ``LOCK_WAIT_SECONDS``: past that, a 409
``project_busy`` asks the operator to try again, instead of everyone else's
requests queueing behind the wait.
"""

import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, get_args

from sqlalchemy import and_, case, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.db import sqlstate, violated_constraint
from beacon.domain.remotes import normalize_remote
from beacon.domain.status import (
    MAX_STALE_AFTER_SECONDS,
    MIN_STALE_AFTER_SECONDS,
    SessionStatus,
    StaleThresholds,
)
from beacon.domain.tasks import TERMINAL_TASK_STATUSES
from beacon.errors import Conflict, Invalid, NotFound, Unprocessable
from beacon.kb import link, paths
from beacon.ledger.queries import pending_live
from beacon.models import (
    AgentSession,
    Event,
    KbPage,
    LedgerCurrent,
    LedgerEntry,
    Project,
    ProjectRepo,
    SeenRemote,
    Task,
)
from beacon.realtime.bus import notify, notify_ref
from beacon.registry import qualified_name

# Checked with `fullmatch`: `$` alone also accepts a trailing newline.
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
# The review guidelines go into the review model's prompt whole, next to the
# diff, so they are bounded (in characters).
MAX_REVIEW_GUIDELINES = 20_000

Lifecycle = Literal["created", "archived", "unarchived", "deleted"]
Listener = Callable[[AsyncSession, Project], Awaitable[None]]

# A list per event, in registration order (tests add and remove listeners).
_listeners: dict[Lifecycle, list[Listener]] = {event: [] for event in get_args(Lifecycle)}


def _register(event: Lifecycle) -> Callable[[Listener], Listener]:
    # A decorator factory: `@on_created` calls the inner function with the
    # decorated function, which stores it and hands it back unchanged.
    def decorator(listener: Listener) -> Listener:
        if listener in _listeners[event]:
            raise ValueError(f"{event} listener {qualified_name(listener)!r} registered twice")
        _listeners[event].append(listener)
        return listener

    return decorator


on_created = _register("created")
on_archived = _register("archived")
on_unarchived = _register("unarchived")
on_deleted = _register("deleted")


async def _fire(event: Lifecycle, db: AsyncSession, project: Project) -> None:
    for listener in _listeners[event]:
        await listener(db, project)


# Up to this many changed sessions get their own `session` frame; more than
# that and one `resync` (panels reload) is cheaper than a burst of
# notifications, each of which makes the listener re-read a row.
FRAME_LIMIT = 50


async def _announce_sessions(db: AsyncSession, session_ids: list[str]) -> None:
    """Tell open panels that these sessions changed (their project, or how
    their staleness is judged), on commit."""
    if len(session_ids) > FRAME_LIMIT:
        await notify(db, "resync", {})
        return
    for session_id in session_ids:
        await notify_ref(db, "session", session_id)


def _check_kb_path(kb_path: str | None) -> None:
    # Only a charset check here; the KB-link package validates the path itself.
    if kb_path is not None and (not paths.KB_PATH.fullmatch(kb_path) or ".." in kb_path):
        raise Invalid(f"kb_path {kb_path!r} is not a relative page path")


# How long project create and delete wait for any one lock (and, in total,
# for their partition DDL's table locks) before they give up.
LOCK_WAIT_SECONDS = 3
# The SQLSTATEs of "lock not granted in time" and "deadlock, this
# transaction was chosen to end it": both mean "busy, try again".
LOCK_NOT_AVAILABLE = "55P03"
_BUSY = {LOCK_NOT_AVAILABLE, "40P01"}


def busy() -> Conflict:
    """The refusal of a project change that could not get its locks in time."""
    return Conflict(
        "the project is busy (another request is using it); try again in a moment",
        code="project_busy",
    )


@asynccontextmanager
async def _bounded_lock_waits(db: AsyncSession) -> AsyncIterator[None]:
    """Every lock taken inside waits at most ``LOCK_WAIT_SECONDS``; one not
    granted by then is a 409 ``project_busy``, not a 500. Back to the
    default (wait as long as it takes) afterwards."""
    await db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT_SECONDS}s'"))
    try:
        yield
    except DBAPIError as err:
        if sqlstate(err) not in _BUSY:
            raise
        raise busy() from None
    await db.execute(text("SET LOCAL lock_timeout = DEFAULT"))


async def _claim_kb_path(db: AsyncSession, kb_path: str, project_id: str) -> None:
    """Refuse ``kb_path`` if it contains or sits in another project's, with
    every other KB path change held off until commit.

    The route checked the same against the KB, but two requests can both
    pass that check before either writes, and a unique index cannot see that
    ``projects/a`` contains ``projects/a/b``. So every KB path change takes
    this lock first and checks again under it: the second waits for the
    first to commit and then sees its path. Take it before writing anything
    to ``projects``: create's partition DDL waits for open writes there, and
    a write made before waiting here could close a cycle with it.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.projects'), hashtext('kb_path'))")
    )
    overlaps = await link.overlapping(db, kb_path, except_project=project_id)
    if overlaps:
        raise link.overlap_refusal(kb_path, overlaps[0])


async def get_by_slug(db: AsyncSession, slug: str) -> Project:
    project = await db.scalar(select(Project).where(Project.slug == slug))
    if project is None:
        raise NotFound(f"no project {slug!r}")
    return project


def require_active(project: Project, *, consequence: str = "") -> None:
    """Refuse a change to an archived project, the one way every service says it.

    ``consequence`` ends the sentence for the caller's case (``"; its ledger
    is read-only"``).

    Raises:
        Conflict: the project is archived (``project_archived``).
    """
    if project.archived_at is not None:
        raise Conflict(
            f"project {project.slug!r} is archived{consequence}", code="project_archived"
        )


async def _lock_create_and_delete(db: AsyncSession) -> None:
    """One project create or delete at a time, until commit.

    Both run ledger partition DDL in their "created"/"deleted" listeners,
    and that DDL waits for every other open write to ``projects`` to finish:
    two of them at once would deadlock. Serialised, each also sees what the
    one before it committed, so a duplicate slug or an already deleted
    project gets the same refusal as it would a moment later.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.projects'), hashtext('lifecycle'))")
    )


async def create_project(
    db: AsyncSession, actor: Principal, *, slug: str, name: str, kb_path: str | None = None
) -> Project:
    if not SLUG.fullmatch(slug):
        raise Invalid("slug must be lowercase letters, digits and '-', at most 63 characters")
    _check_kb_path(kb_path)
    await _lock_create_and_delete(db)
    if await db.scalar(select(Project.project_id).where(Project.slug == slug)) is not None:
        raise Conflict(f"project {slug!r} already exists")

    project = Project(
        project_id=secrets.token_hex(8),
        slug=slug,
        name=name,
        kb_path=kb_path,
        created_at=utcnow(),
    )
    if kb_path is not None:
        # After the lifecycle lock: every holder of both takes them in this order.
        await _claim_kb_path(db, kb_path, project.project_id)
    # Written now (still uncommitted), so listeners that reference the new
    # row with a foreign key can see it.
    db.add(project)
    await db.flush()
    audit.record(
        db,
        actor,
        "project.create",
        target=project.project_id,
        payload={"slug": slug},
        detail=audit.detail(slug=slug),
    )
    async with _bounded_lock_waits(db):
        await _fire("created", db, project)
    return project


async def update_project(
    db: AsyncSession,
    actor: Principal,
    slug: str,
    *,
    name: str | None = None,
    kb_path: str | None = None,
    clear_kb_path: bool = False,
) -> Project:
    project = await get_by_slug(db, slug)
    changes: dict[str, str | None] = {}
    if kb_path is not None and kb_path != project.kb_path:
        _check_kb_path(kb_path)
        # Before any other change: nothing may be written while it waits.
        await _claim_kb_path(db, kb_path, project.project_id)
        project.kb_path = changes["kb_path"] = kb_path
    elif clear_kb_path and project.kb_path is not None:
        project.kb_path = changes["kb_path"] = None
    if name is not None and name != project.name:
        project.name = changes["name"] = name
    if changes:
        audit.record(
            db,
            actor,
            "project.update",
            target=project.project_id,
            payload=changes,
            # Which fields, never the name or path typed.
            detail=audit.detail(changed=",".join(sorted(changes))),
        )
    return project


async def set_stale_after(
    db: AsyncSession, actor: Principal, slug: str, seconds: int | None
) -> Project:
    """Set how long the project's sessions may stay quiet before they are
    stale; ``None`` goes back to the server default.

    Separate from ``update_project`` because ``None`` is a real value here
    (not "leave it"), and because the change re-judges every live session of
    the project, so open panels hear about each of them.

    Raises:
        Unprocessable: ``seconds`` is outside one minute to one week.
    """
    if seconds is not None and not MIN_STALE_AFTER_SECONDS <= seconds <= MAX_STALE_AFTER_SECONDS:
        raise Unprocessable(
            f"stale_after_seconds must be between {MIN_STALE_AFTER_SECONDS} "
            f"and {MAX_STALE_AFTER_SECONDS}"
        )
    project = await get_by_slug(db, slug)
    if seconds == project.stale_after_seconds:
        return project
    project.stale_after_seconds = seconds
    audit.record(
        db,
        actor,
        "project.update",
        target=project.project_id,
        payload={"stale_after_seconds": seconds},
        detail=audit.detail(stale_after_seconds="default" if seconds is None else seconds),
    )
    # One more than the limit is enough to know a resync is due.
    live = await db.scalars(
        select(AgentSession.session_id)
        .where(
            AgentSession.project_id == project.project_id,
            AgentSession.status != SessionStatus.DONE,
        )
        .order_by(AgentSession.session_id)
        .limit(FRAME_LIMIT + 1)
    )
    await _announce_sessions(db, list(live))
    return project


async def set_review_guidelines(
    db: AsyncSession, actor: Principal, slug: str, guidelines: str | None
) -> Project:
    """Set what the review model checks the project's pull requests against;
    ``None`` (or blank text) goes back to Beacon's built-in guidelines.

    Separate from ``update_project`` for the same reason as
    ``set_stale_after``: ``None`` is a real value here, not "leave it".

    Raises:
        Unprocessable: the text is longer than ``MAX_REVIEW_GUIDELINES``
            characters, or holds a NUL character (Postgres cannot store one).
    """
    if guidelines is not None and not guidelines.strip():
        guidelines = None
    if guidelines is not None:
        if len(guidelines) > MAX_REVIEW_GUIDELINES:
            raise Unprocessable(
                f"review_guidelines must be at most {MAX_REVIEW_GUIDELINES} characters"
            )
        if "\x00" in guidelines:
            raise Unprocessable("review_guidelines must not contain NUL characters")
    project = await get_by_slug(db, slug)
    if guidelines == project.review_guidelines:
        return project
    project.review_guidelines = guidelines
    audit.record(
        db,
        actor,
        "project.update",
        target=project.project_id,
        payload={"review_guidelines": guidelines},
        detail=audit.detail(changed="review_guidelines"),
    )
    return project


async def archive_project(db: AsyncSession, actor: Principal, slug: str) -> Project:
    project = await get_by_slug(db, slug)
    if project.archived_at is None:
        project.archived_at = utcnow()
        audit.record(
            db,
            actor,
            "project.archive",
            target=project.project_id,
            detail=audit.detail(slug=project.slug),
        )
        await _fire("archived", db, project)
    return project


async def unarchive_project(db: AsyncSession, actor: Principal, slug: str) -> Project:
    project = await get_by_slug(db, slug)
    if project.archived_at is not None:
        project.archived_at = None
        audit.record(
            db,
            actor,
            "project.unarchive",
            target=project.project_id,
            detail=audit.detail(slug=project.slug),
        )
        await _fire("unarchived", db, project)
    return project


async def _refuse_open_tasks(db: AsyncSession, project: Project, *, lock: bool = False) -> None:
    """Refuse the delete while the project has unfinished tasks. ``lock``:
    lock all of its tasks (the delete's cascade writes them) until commit."""
    statuses = select(Task.status).where(Task.project_id == project.project_id)
    if lock:
        statuses = statuses.with_for_update()
    unfinished = sum(s not in TERMINAL_TASK_STATUSES for s in await db.scalars(statuses))
    if unfinished:
        raise Conflict(
            f"project {project.slug!r} has {unfinished} unfinished task(s); "
            "cancel or finish them before deleting it",
            code="project_has_open_tasks",
        )


async def delete_project(db: AsyncSession, actor: Principal, slug: str, *, confirm: str) -> None:
    """Delete a project for good. ``confirm`` must repeat the slug: deleting
    also drops whatever other packages keep per project.

    Refused while the project has unfinished tasks: without their project
    they would be assignable to a session of any project (409
    ``project_has_open_tasks``; cancel or finish them first)."""
    if confirm != slug:
        raise Invalid("to delete a project, pass its slug again as `confirm`")
    await _lock_create_and_delete(db)
    project = await get_by_slug(db, slug)
    async with _bounded_lock_waits(db):
        # The rows the cascade writes are locked here, before the listeners'
        # DDL takes its table locks: ingest and assign lock their row first
        # and read ``projects`` after, so the other order would deadlock.
        await _refuse_open_tasks(db, project, lock=True)
        # Sessions outlive the project, in none (what ON DELETE SET NULL
        # would do at the end), and open panels are told.
        unlinked = await db.scalars(
            update(AgentSession)
            .where(AgentSession.project_id == project.project_id)
            .values(project_id=None)
            .returning(AgentSession.session_id)
        )
        await _announce_sessions(db, list(unlinked))
        await _fire("deleted", db, project)
        # Again, now that the DDL holds ``projects``: a task filed while it
        # waited has committed, and no new one can be filed until commit.
        await _refuse_open_tasks(db, project)
        audit.record(
            db,
            actor,
            "project.delete",
            target=project.project_id,
            payload={"slug": slug},
            detail=audit.detail(slug=slug),
        )
        # Repos go with it (ON DELETE CASCADE); finished tasks keep existing
        # with project_id set to NULL (ON DELETE SET NULL). Flushed here, so
        # a lock it waits for is bounded too.
        await db.delete(project)
        await db.flush()


async def add_repo(db: AsyncSession, actor: Principal, slug: str, remote_url: str) -> str:
    """Map a repository to the project; returns its normalised form."""
    remote = normalize_remote(remote_url)
    if remote is None:
        raise Invalid("not a git remote URL Beacon understands (e.g. github.com/owner/repo)")
    project = await get_by_slug(db, slug)
    require_active(project, consequence=" and takes no new repositories")
    owner = await db.scalar(
        select(ProjectRepo.project_id).where(ProjectRepo.remote_url_normalized == remote)
    )
    if owner is not None and owner != project.project_id:
        raise Conflict(f"{remote} already belongs to another project", code="repo_taken")

    if owner is None:
        try:
            # A savepoint, as in _flush_project: another request may have
            # mapped the repo since the check above (primary key).
            async with db.begin_nested():
                db.add(
                    ProjectRepo(
                        remote_url_normalized=remote,
                        project_id=project.project_id,
                        added_at=utcnow(),
                    )
                )
                await db.flush()
        except IntegrityError as err:
            if violated_constraint(err) != "pk_project_repos":
                raise
            # The other request committed, so this read sees its owner.
            owner = await db.scalar(
                select(ProjectRepo.project_id).where(ProjectRepo.remote_url_normalized == remote)
            )
            if owner != project.project_id:
                raise Conflict(
                    f"{remote} already belongs to another project", code="repo_taken"
                ) from None
    # Backfill: sessions already seen from this repo join the project now.
    # It also runs when the repo was already mapped (idempotent re-add), so
    # a session that ingest left unassigned in a race is repaired. Only
    # unassigned sessions are touched, which also lets Postgres use the
    # partial index ix_sessions_unassigned_remote.
    # RETURNING hands back the ids of the rows the UPDATE changed.
    changed = await db.scalars(
        update(AgentSession)
        .where(AgentSession.git_remote == remote, AgentSession.project_id.is_(None))
        .values(project_id=project.project_id)
        .returning(AgentSession.session_id)
    )
    await _announce_sessions(db, list(changed))
    if owner is not None:
        return remote  # already here: nothing to audit
    # ``remote`` is normalised: host and path, no user or token in it.
    audit.record(
        db,
        actor,
        "project.repo_add",
        target=project.project_id,
        payload={"remote": remote},
        detail=audit.detail(remote=remote),
    )
    return remote


async def remove_repo(db: AsyncSession, actor: Principal, slug: str, remote_url: str) -> None:
    remote = normalize_remote(remote_url) or remote_url
    project = await get_by_slug(db, slug)
    repo = await db.get(ProjectRepo, remote)
    if repo is None or repo.project_id != project.project_id:
        raise NotFound(f"{remote} is not a repository of {slug!r}")
    await db.delete(repo)
    changed = await db.scalars(
        update(AgentSession)
        .where(AgentSession.git_remote == remote, AgentSession.project_id == project.project_id)
        .values(project_id=None)
        .returning(AgentSession.session_id)
    )
    changed_ids = list(changed)
    await _announce_sessions(db, changed_ids)
    # The repo is unassigned again: make it show up in the panel at once, not
    # only after the next event. Its sessions are still stored, so their own
    # numbers seed the row; a row from earlier events is left as it is.
    latest = (
        await db.execute(
            select(AgentSession.cwd)
            .where(AgentSession.session_id.in_(changed_ids))
            .order_by(AgentSession.last_event_received_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    event_count = await db.scalar(
        select(func.count()).select_from(Event).where(Event.session_id.in_(changed_ids))
    )
    now = utcnow()
    await db.execute(
        insert(SeenRemote)
        .values(
            remote_url_normalized=remote,
            first_seen_at=now,
            last_seen_at=now,
            event_count=event_count or 0,
            example_cwd=latest,
        )
        .on_conflict_do_nothing(index_elements=[SeenRemote.remote_url_normalized])
    )
    audit.record(
        db,
        actor,
        "project.repo_remove",
        target=project.project_id,
        payload={"remote": remote},
        # The stored key, which is normalised (no user or token in it).
        detail=audit.detail(remote=repo.remote_url_normalized),
    )


async def record_seen_remote(
    db: AsyncSession, remote: str, *, cwd: str | None, at: datetime
) -> None:
    """Note one event from a repository that belongs to no project, so the
    panel can list it as unassigned (the caller commits).

    One upsert statement: Postgres increments the count under the row's lock,
    so events arriving at once are all counted. ``at`` is Beacon's clock; the
    cwd kept is the one of the newest event.
    """
    new = insert(SeenRemote).values(
        remote_url_normalized=remote,
        first_seen_at=at,
        last_seen_at=at,
        event_count=1,
        example_cwd=cwd,
    )
    excluded = new.excluded  # Postgres's name for the row we tried to insert
    await db.execute(
        new.on_conflict_do_update(
            index_elements=[SeenRemote.remote_url_normalized],
            set_={
                "event_count": SeenRemote.event_count + 1,
                "last_seen_at": func.greatest(SeenRemote.last_seen_at, excluded.last_seen_at),
                # An event received out of order counts, but does not take
                # over the "latest" cwd.
                "example_cwd": case(
                    (
                        SeenRemote.last_seen_at <= excluded.last_seen_at,
                        func.coalesce(excluded.example_cwd, SeenRemote.example_cwd),
                    ),
                    else_=SeenRemote.example_cwd,
                ),
            },
        )
    )


async def project_for_remote(db: AsyncSession, remote: str | None) -> str | None:
    """The project a normalised remote belongs to, if any (used by ingest)."""
    if remote is None:
        return None
    return await db.scalar(
        select(ProjectRepo.project_id).where(ProjectRepo.remote_url_normalized == remote)
    )


async def repos_by_project(db: AsyncSession) -> dict[str, list[str]]:
    rows = await db.execute(
        select(ProjectRepo.project_id, ProjectRepo.remote_url_normalized).order_by(
            ProjectRepo.remote_url_normalized
        )
    )
    repos: dict[str, list[str]] = {}
    for project_id, remote in rows:
        repos.setdefault(project_id, []).append(remote)
    return repos


def _no_sessions() -> dict[SessionStatus, int]:
    return {status: 0 for status in SessionStatus}


@dataclass(frozen=True, slots=True)
class ProjectCounts:
    """What the panel's project cards and headers show. The defaults are the
    numbers of a project with nothing in it."""

    # Every status is a key, done sessions included (a session that ended is
    # still part of the project's history).
    sessions_by_status: dict[SessionStatus, int] = field(default_factory=_no_sessions)
    # Tasks that are not done or cancelled (failed and review still need someone).
    open_tasks: int = 0
    # Proposals waiting for a verdict: the review queue's rule, so an archived
    # project (whose ledger is read-only) has none.
    pending_proposals: int = 0
    oldest_pending_at: datetime | None = None
    # KB pages the owner marked shared: the Knowledge tab's "shared" tile.
    kb_shared: int = 0

    @property
    def session_count(self) -> int:
        return sum(self.sessions_by_status.values())


async def counts_by_project(
    db: AsyncSession, project_id: str | None = None
) -> dict[str, ProjectCounts]:
    """The panel's counts per project: four grouped queries however many
    projects there are, or for just ``project_id``. A project with nothing to
    count has no key; use ``ProjectCounts()`` for it."""
    sessions: dict[str, dict[SessionStatus, int]] = {}
    session_rows = select(AgentSession.project_id, AgentSession.status, func.count()).group_by(
        AgentSession.project_id, AgentSession.status
    )
    task_rows = select(Task.project_id, func.count()).group_by(Task.project_id)
    # One row per subject with a proposal waiting; the left join to the ledger
    # brings that proposal's time, and min() picks the oldest of them.
    pending_rows = (
        select(LedgerCurrent.project_id, func.count(), func.min(LedgerEntry.recorded_at))
        .join(Project, Project.project_id == LedgerCurrent.project_id)
        .outerjoin(
            LedgerEntry,
            and_(
                LedgerEntry.project_id == LedgerCurrent.project_id,
                LedgerEntry.seq == LedgerCurrent.pending_seq,
            ),
        )
        .where(pending_live())
        .group_by(LedgerCurrent.project_id)
    )
    # Same predicate as retrieval/inventory.py's shared count.
    kb_rows = (
        select(KbPage.project_id, func.count())
        .where(KbPage.deleted_at.is_(None), KbPage.shared_body.is_not(None))
        .group_by(KbPage.project_id)
    )
    if project_id is not None:
        session_rows = session_rows.where(AgentSession.project_id == project_id)
        task_rows = task_rows.where(Task.project_id == project_id)
        pending_rows = pending_rows.where(LedgerCurrent.project_id == project_id)
        kb_rows = kb_rows.where(KbPage.project_id == project_id)
    else:
        # NULL project ids (unassigned) are not a project's.
        session_rows = session_rows.where(AgentSession.project_id.is_not(None))
        task_rows = task_rows.where(Task.project_id.is_not(None))
        kb_rows = kb_rows.where(KbPage.project_id.is_not(None))

    for pid, status, n in await db.execute(session_rows):
        if pid is not None:  # the WHERE excludes NULL; this tells mypy
            sessions.setdefault(pid, _no_sessions())[status] = n
    open_tasks = {
        pid: n
        for pid, n in await db.execute(task_rows.where(Task.status.not_in(TERMINAL_TASK_STATUSES)))
        if pid is not None
    }
    pending = {pid: (n, oldest) for pid, n, oldest in await db.execute(pending_rows)}
    kb_shared = {pid: n for pid, n in await db.execute(kb_rows) if pid is not None}

    ids = sessions.keys() | open_tasks.keys() | pending.keys() | kb_shared.keys()
    return {
        pid: ProjectCounts(
            sessions_by_status=sessions.get(pid) or _no_sessions(),
            open_tasks=open_tasks.get(pid, 0),
            pending_proposals=pending.get(pid, (0, None))[0],
            oldest_pending_at=pending.get(pid, (0, None))[1],
            kb_shared=kb_shared.get(pid, 0),
        )
        for pid in ids
    }


async def stale_thresholds(
    db: AsyncSession, project_ids: Iterable[str | None], default: timedelta
) -> StaleThresholds:
    """The staleness thresholds of a batch of sessions' projects, in one
    query however many sessions (none when no session has a project).
    ``default`` is the server's, ``Settings.stale_after``."""
    wanted = {project_id for project_id in project_ids if project_id is not None}
    if not wanted:
        return StaleThresholds(default)
    rows = await db.execute(
        select(Project.project_id, Project.stale_after_seconds).where(
            Project.project_id.in_(wanted), Project.stale_after_seconds.is_not(None)
        )
    )
    overrides = {project_id: seconds for project_id, seconds in rows if seconds is not None}
    return StaleThresholds(default, overrides)


async def stale_after_for(
    db: AsyncSession, project_id: str | None, default: timedelta
) -> timedelta:
    """The staleness threshold of one session's project."""
    thresholds = await stale_thresholds(db, [project_id], default)
    return thresholds.for_project(project_id)
