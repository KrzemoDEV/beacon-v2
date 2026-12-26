"""A project's repositories (normalised git remotes), and the remotes seen
without a project.

A session belongs to a project when its remote belongs to that project; the
mapping is stored on the session (``sessions.project_id``) and kept up to
date in both directions: an event carrying a known remote sets it, and adding
or removing a repo backfills or clears it for sessions already seen. Beacon
keeps only sessions of a project (ingest drops the first event of any
other), so the repos that sent such events are remembered in
``seen_remotes`` (``record_seen_remote``). The repository's pull requests
(``pull_requests.project_id``) follow it the same way.

The rules of ``beacon.projects`` apply: the acting ``Principal``, one audit
row, no commit.
"""

from datetime import datetime

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, projects
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.db import violated_constraint
from beacon.domain.remotes import normalize_remote
from beacon.errors import Conflict, Invalid, NotFound
from beacon.github import pulls
from beacon.models import AgentSession, Event, ProjectRepo, SeenRemote


async def add_repo(db: AsyncSession, actor: Principal, slug: str, remote_url: str) -> str:
    """Map a repository to the project; returns its normalised form."""
    remote = normalize_remote(remote_url)
    if remote is None:
        raise Invalid("not a git remote URL Beacon understands (e.g. github.com/owner/repo)")
    project = await projects.get_by_slug(db, slug)
    projects.require_active(project, consequence=" and takes no new repositories")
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
    await projects.announce_sessions(db, list(changed))
    await pulls.refile(db, remote)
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
    project = await projects.get_by_slug(db, slug)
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
    await projects.announce_sessions(db, changed_ids)
    await pulls.refile(db, remote)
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
