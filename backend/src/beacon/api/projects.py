"""Projects and their repositories, for the panel.

The routes are thin: they parse the request, call ``beacon.projects`` with
the logged-in principal, and commit. The rules (and the audit rows) live in
the service, so a chat action can reuse them later without HTTP.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, select

from beacon import project_counts, project_repos, projects
from beacon.api.deps import CurrentUser, Db, HumanPrincipal
from beacon.api.kb import Kb
from beacon.api.params import UrlText
from beacon.api.schemas import StatusCounts
from beacon.domain.status import MAX_STALE_AFTER_SECONDS, MIN_STALE_AFTER_SECONDS
from beacon.kb import link
from beacon.models import Project, ProjectRepo, SeenRemote

router = APIRouter(tags=["projects"], dependencies=[CurrentUser])


class ProjectCreate(BaseModel):
    # The slug rule itself (pattern, 63 characters) lives in the service, so
    # every caller gets the same 400 and message; this only bounds the input.
    slug: str = Field(max_length=200)
    name: str = Field(min_length=1, max_length=200)
    kb_path: str | None = Field(default=None, max_length=200)
    # Settings and repositories join the create, so one request makes a
    # complete project (or, if anything is refused, none at all).
    repos: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=50)
    review_guidelines: str | None = Field(default=None, max_length=projects.MAX_REVIEW_GUIDELINES)
    stale_after_seconds: int | None = Field(
        default=None, ge=MIN_STALE_AFTER_SECONDS, le=MAX_STALE_AFTER_SECONDS
    )


class ProjectPatch(BaseModel):
    """Only the fields present in the body change. ``"kb_path": null``
    clears the path; leaving ``kb_path`` out keeps it. The same goes for
    ``stale_after_seconds`` (``null`` goes back to the server default) and
    for ``review_guidelines`` (``null`` goes back to Beacon's built-in ones)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    kb_path: str | None = Field(default=None, max_length=200)
    stale_after_seconds: int | None = Field(
        default=None, ge=MIN_STALE_AFTER_SECONDS, le=MAX_STALE_AFTER_SECONDS
    )
    review_guidelines: str | None = Field(default=None, max_length=projects.MAX_REVIEW_GUIDELINES)


class RepoAdd(BaseModel):
    remote_url: str = Field(max_length=500)


class ProjectOut(BaseModel):
    project_id: str
    slug: str
    name: str
    kb_path: str | None
    created_at: datetime
    archived_at: datetime | None
    # This project's own staleness threshold; None means the server default
    # (GET /api/health shows it).
    stale_after_seconds: int | None
    # What the review model checks this project's pull requests against;
    # None means Beacon's built-in guidelines.
    review_guidelines: str | None
    repos: list[str]
    # Every session ever mapped to the project: the sum of sessions_by_status.
    session_count: int
    # The counts below are for the panel (this router needs the panel login);
    # they include private and quarantined proposals.
    # Always all five statuses, done sessions included.
    sessions_by_status: StatusCounts
    # Tasks not done or cancelled.
    open_tasks: int
    # Proposals waiting for a verdict, as in the review queue (an archived
    # project has none), and when the oldest of them was recorded.
    pending_proposals: int
    oldest_pending_at: datetime | None
    # KB pages marked shared: what the Knowledge tab's KB pages tile calls shared.
    kb_shared: int


class UnassignedRepo(BaseModel):
    git_remote: str
    # Events received from it while no project owned it. Sessions of such
    # repos are not stored, so there is no session count.
    event_count: int
    last_seen_at: datetime
    example_cwd: str | None


async def _out(db: Db, project: Project) -> ProjectOut:
    repos = await db.scalars(
        select(ProjectRepo.remote_url_normalized)
        .where(ProjectRepo.project_id == project.project_id)
        .order_by(ProjectRepo.remote_url_normalized)
    )
    counts = await project_counts.counts_by_project(db, project.project_id)
    return _build(
        project, list(repos), counts.get(project.project_id, project_counts.ProjectCounts())
    )


def _build(project: Project, repos: list[str], counts: project_counts.ProjectCounts) -> ProjectOut:
    return ProjectOut(
        project_id=project.project_id,
        slug=project.slug,
        name=project.name,
        kb_path=project.kb_path,
        created_at=project.created_at,
        archived_at=project.archived_at,
        stale_after_seconds=project.stale_after_seconds,
        review_guidelines=project.review_guidelines,
        repos=repos,
        session_count=counts.session_count,
        sessions_by_status=StatusCounts.build(counts.sessions_by_status),
        open_tasks=counts.open_tasks,
        pending_proposals=counts.pending_proposals,
        oldest_pending_at=counts.oldest_pending_at,
        kb_shared=counts.kb_shared,
    )


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(db: Db) -> list[ProjectOut]:
    """Live projects first, then archived; alphabetical by slug. Six
    queries in total, however many projects there are."""
    rows = await db.scalars(
        select(Project).order_by(Project.archived_at.is_not(None), Project.slug)
    )
    repos = await project_repos.repos_by_project(db)
    counts = await project_counts.counts_by_project(db)
    empty = project_counts.ProjectCounts()
    return [_build(p, repos.get(p.project_id, []), counts.get(p.project_id, empty)) for p in rows]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, db: Db, actor: HumanPrincipal, kb: Kb) -> ProjectOut:
    """One transaction: the project, its settings and its repositories. A
    refusal at any step (a repository another project owns, a bad remote)
    rolls all of it back, so nothing half-made is left to clean up."""
    kb_path = None
    if body.kb_path is not None:
        # Checked against the KB itself: 409 when the KB link is off, 422
        # for a path that does not exist. Overlap with another project's is
        # checked by the service, under its lock (also a 422).
        kb_path = await link.check_kb_path(kb, body.kb_path)
    project = await projects.create_project(
        db, actor, slug=body.slug, name=body.name, kb_path=kb_path
    )
    if body.stale_after_seconds is not None:
        await projects.set_stale_after(db, actor, body.slug, body.stale_after_seconds)
    if body.review_guidelines is not None:
        await projects.set_review_guidelines(db, actor, body.slug, body.review_guidelines)
    for remote in body.repos:
        await project_repos.add_repo(db, actor, body.slug, remote)
    await db.commit()
    return await _out(db, project)


@router.get("/projects/{slug}", response_model=ProjectOut)
async def get_project(slug: UrlText, db: Db) -> ProjectOut:
    return await _out(db, await projects.get_by_slug(db, slug))


@router.patch("/projects/{slug}", response_model=ProjectOut)
async def update_project(
    slug: UrlText, body: ProjectPatch, db: Db, actor: HumanPrincipal, kb: Kb
) -> ProjectOut:
    kb_path = None
    if body.kb_path is not None:
        current = await projects.get_by_slug(db, slug)
        changed = body.kb_path != current.kb_path
        # End the read before the KB is asked: a project delete's DDL waits
        # for every open transaction that has read ``projects``.
        await db.rollback()
        if changed:
            kb_path = await link.check_kb_path(kb, body.kb_path)
    # model_fields_set: the fields the client actually sent, which is how
    # "kb_path: null" (clear it) differs from no kb_path at all (keep it).
    # Clearing needs no KB: unlinking works even with the KB link off.
    project = await projects.update_project(
        db,
        actor,
        slug,
        name=body.name,
        kb_path=kb_path,
        clear_kb_path="kb_path" in body.model_fields_set and body.kb_path is None,
    )
    if "stale_after_seconds" in body.model_fields_set:
        project = await projects.set_stale_after(db, actor, slug, body.stale_after_seconds)
    if "review_guidelines" in body.model_fields_set:
        project = await projects.set_review_guidelines(db, actor, slug, body.review_guidelines)
    await db.commit()
    return await _out(db, project)


@router.post("/projects/{slug}/archive", response_model=ProjectOut)
async def archive_project(slug: UrlText, db: Db, actor: HumanPrincipal) -> ProjectOut:
    project = await projects.archive_project(db, actor, slug)
    await db.commit()
    return await _out(db, project)


@router.post("/projects/{slug}/unarchive", response_model=ProjectOut)
async def unarchive_project(slug: UrlText, db: Db, actor: HumanPrincipal) -> ProjectOut:
    project = await projects.unarchive_project(db, actor, slug)
    await db.commit()
    return await _out(db, project)


@router.delete("/projects/{slug}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    slug: UrlText, db: Db, actor: HumanPrincipal, confirm: Annotated[UrlText, Query()] = ""
) -> None:
    await projects.delete_project(db, actor, slug, confirm=confirm)
    await db.commit()


@router.post("/projects/{slug}/repos", response_model=ProjectOut)
async def add_repo(slug: UrlText, body: RepoAdd, db: Db, actor: HumanPrincipal) -> ProjectOut:
    await project_repos.add_repo(db, actor, slug, body.remote_url)
    await db.commit()
    return await _out(db, await projects.get_by_slug(db, slug))


@router.delete("/projects/{slug}/repos", response_model=ProjectOut)
async def remove_repo(
    slug: UrlText, db: Db, actor: HumanPrincipal, remote: Annotated[UrlText, Query(max_length=500)]
) -> ProjectOut:
    await project_repos.remove_repo(db, actor, slug, remote)
    await db.commit()
    return await _out(db, await projects.get_by_slug(db, slug))


@router.get("/repos/unassigned", response_model=list[UnassignedRepo])
async def unassigned_repos(db: Db) -> list[UnassignedRepo]:
    """Remotes that sent events while no project owned them, most recent first.
    A repo a project owns now is left out (its row stays, in case the project
    lets it go again)."""
    rows = await db.scalars(
        select(SeenRemote)
        .where(
            ~exists().where(ProjectRepo.remote_url_normalized == SeenRemote.remote_url_normalized)
        )
        .order_by(SeenRemote.last_seen_at.desc())
    )
    return [
        UnassignedRepo(
            git_remote=seen.remote_url_normalized,
            event_count=seen.event_count,
            last_seen_at=seen.last_seen_at,
            example_cwd=seen.example_cwd,
        )
        for seen in rows
    ]
