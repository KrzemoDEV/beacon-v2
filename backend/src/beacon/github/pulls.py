"""What GitHub says about a pull request, written to Beacon's one record of it
(``models.Pull``), for everyone who reads GitHub: the sync, the review page
and a merge.

The title, the author and the branch names are other people's text: bounded
here, kept as data, shown as text.

**A repository's name is not its identity.** GitHub lets one be renamed or
transferred, and gives the old name to another. ``models.GitHubRepo`` holds
GitHub's id beside each name; pull requests are stored under the current one
and follow it (``claim_name``). Projects and tasks keep the name they were
given, so both are looked up by every name the repository has had.

Nothing here commits.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, Final

from sqlalchemy import ColumnElement, Text, and_, cast, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from beacon.clock import utcnow
from beacon.domain.checks import CiReport
from beacon.domain.reviews import UNKNOWN_REPO, Diff, PrState
from beacon.github.client import PullRequest
from beacon.ids import new_id
from beacon.models import GitHubRepo, ProjectRepo, Pull
from beacon.realtime.bus import notify
from beacon.text import visible_line

# GitHub's own limits are close to these: nothing real is cut.
MAX_TITLE_CHARS: Final = 256
MAX_AUTHOR_CHARS: Final = 100
MAX_BRANCH_CHARS: Final = 255
# A live update names at most this many pull requests (a notification has a
# size limit); more is "any of them".
MAX_ANNOUNCED: Final = 100
# Checks that did not pass, kept by name with a pull request.
MAX_KEPT_CHECKS: Final = 30


def _columns(pull: PullRequest) -> dict[str, Any]:
    return {
        "number": pull.number,
        "title": visible_line(pull.title)[:MAX_TITLE_CHARS],
        "author": None if pull.author is None else visible_line(pull.author)[:MAX_AUTHOR_CHARS],
        "url": pull.url,
        "state": pull.state.value,
        "draft": pull.draft,
        "from_fork": pull.from_fork,
        # Not cleaned like a title: another branch's name must not become a
        # task's. git allows no control character in one.
        "base_branch": pull.base_ref[:MAX_BRANCH_CHARS],
        "head_branch": pull.head_ref[:MAX_BRANCH_CHARS],
        "head_sha": pull.head_sha,
        "created_at": pull.created_at,
        "updated_at": pull.updated_at,
        "merged_at": pull.merged_at,
        "closed_at": pull.closed_at,
    }


async def store(db: AsyncSession, repo: str, found: Iterable[PullRequest]) -> list[str]:
    """Write ``found``, pull requests of ``repo``, and return the ids of the
    ones that are new or changed (the caller commits).

    One statement, so two readers of the same pull request never insert it
    twice, and an unchanged one is recognised by the database itself. A list
    read before someone else stored something newer changes nothing (``_newer``)."""
    # By number: a list read in pages can name one twice when it moves meanwhile.
    columns = {pull.number: _columns(pull) for pull in found}
    if not columns:
        return []
    # The project is looked up again each time: a repository may change hands.
    shared = {
        "repo": repo,
        "project_id": await _owner(db, await names_of(db, repo)),
        "checked_at": utcnow(),
    }
    new = insert(Pull).values([{"pull_id": new_id(), **shared, **row} for row in columns.values()])
    compared = [*next(iter(columns.values())), "project_id"]
    changed = await db.scalars(
        new.on_conflict_do_update(
            index_elements=[Pull.repo, Pull.number],
            set_={name: new.excluded[name] for name in compared},
            where=_newer({name: new.excluded[name] for name in compared}),
        ).returning(Pull.pull_id)
    )
    changed_ids = list(changed)
    await mark_checked(db, repo, columns)
    return changed_ids


async def update_one(db: AsyncSession, pull_id: str, found: PullRequest) -> bool:
    """Write what GitHub says now onto a stored pull request, whatever its
    repository is called meanwhile; whether it changed (the caller commits)."""
    columns = _columns(found)
    changed = await db.scalar(
        update(Pull)
        .where(Pull.pull_id == pull_id, _newer(columns))
        .values(**columns)
        .returning(Pull.pull_id)
    )
    await db.execute(update(Pull).where(Pull.pull_id == pull_id).values(checked_at=utcnow()))
    return changed is not None


async def store_ci(db: AsyncSession, pull_id: str, diff: Diff, report: CiReport) -> bool:
    """Keep the summary of ``report``, read for ``diff``; whether it changed
    (the caller commits). Nothing is written once the pull request moved on."""
    headline = report.headline
    summary = {
        "head_sha": diff.head_sha,
        "base_branch": diff.base_branch,
        "state": report.state.value,
        "blocking": report.refusal is not None,
        "refusal": report.refusal,
        "check": None if headline is None else headline.name,
        "url": None if headline is None else headline.url,
        "not_passed": [
            {
                "name": check.name,
                "state": check.state.value,
                "required": check.required,
                "url": check.url,
            }
            for check in report.not_passed[:MAX_KEPT_CHECKS]
        ],
        "not_kept": max(0, len(report.not_passed) - MAX_KEPT_CHECKS),
        "unread": sorted(source.value for source in report.unread),
    }
    same = and_(
        Pull.pull_id == pull_id,
        Pull.head_sha == diff.head_sha,
        Pull.base_branch == diff.base_branch,
    )
    changed = await db.scalar(
        update(Pull)
        .where(same, Pull.ci.is_distinct_from(summary))
        .values(ci=summary)
        .returning(Pull.pull_id)
    )
    await db.execute(update(Pull).where(same).values(ci_checked_at=utcnow()))
    return changed is not None


def _newer(columns: Mapping[str, Any]) -> ColumnElement[bool]:
    """Whether ``columns`` say something else about the stored row, and not
    something older: GitHub's ``updated_at`` decides. Merged is final, so an
    answer from the same second as the merge does not open it again."""
    return and_(
        Pull.updated_at <= columns["updated_at"],
        or_(Pull.state != PrState.MERGED.value, columns["state"] == PrState.MERGED.value),
        or_(*(getattr(Pull, name).is_distinct_from(value) for name, value in columns.items())),
    )


async def mark_checked(db: AsyncSession, repo: str, numbers: Collection[int]) -> None:
    await db.execute(
        update(Pull).where(Pull.repo == repo, Pull.number.in_(numbers)).values(checked_at=utcnow())
    )


async def announce(db: AsyncSession, pull_ids: Collection[str]) -> None:
    """Tell open panels which pull requests changed, or what Beacon holds of
    their review, once the transaction commits. Ids only: the panel re-reads."""
    if not pull_ids:
        return
    named = sorted(pull_ids) if len(pull_ids) <= MAX_ANNOUNCED else None
    await notify(db, "pull", {"pull_ids": named})


async def announce_all(db: AsyncSession) -> None:
    """Tell open panels to read the list again: which repositories can be
    read changed, not a pull request."""
    await notify(db, "pull", {"pull_ids": []})


# --- the names of a repository -------------------------------------------------------------


async def names_of(db: AsyncSession, repo: str) -> list[str]:
    """``repo`` and every other name Beacon knows the same repository by."""
    same = aliased(GitHubRepo)
    others = await db.scalars(
        select(same.repo)
        .join(GitHubRepo, GitHubRepo.github_id == same.github_id)
        .where(GitHubRepo.repo == repo, same.repo != repo)
    )
    return [repo, *others]


async def current_name(db: AsyncSession, repo: str) -> str:
    """What GitHub calls ``repo`` now: a task keeps the name it was given."""
    now = aliased(GitHubRepo)
    found = await db.scalar(
        select(now.repo)
        .join(GitHubRepo, GitHubRepo.github_id == now.github_id)
        .where(GitHubRepo.repo == repo, now.installed)
    )
    return found or repo


async def _owner(db: AsyncSession, names: Sequence[str]) -> str | None:
    """The project that owns the repository, by its first name if it can."""
    return await db.scalar(
        select(ProjectRepo.project_id)
        .where(ProjectRepo.remote_url_normalized.in_(names))
        .order_by((ProjectRepo.remote_url_normalized == names[0]).desc())
        .limit(1)
    )


async def refile(db: AsyncSession, repo: str) -> None:
    """File the repository's pull requests under the project that owns it now
    (the caller commits)."""
    names = await names_of(db, repo)
    project_id = await _owner(db, names)
    moved = await db.scalars(
        update(Pull)
        .where(Pull.repo.in_(names), Pull.project_id.is_distinct_from(project_id))
        .values(project_id=project_id)
        .returning(Pull.pull_id)
    )
    await announce(db, list(moved))


async def claim_name(db: AsyncSession, repo: str, github_id: int) -> None:
    """``repo`` is what GitHub calls the repository ``github_id`` now (the
    caller commits). Pull requests stored under its earlier names come along;
    those of another repository that had this name before make way."""
    held = await db.get(GitHubRepo, repo, populate_existing=True)
    if held is not None and held.github_id == github_id and held.installed:
        return
    if held is not None and held.github_id not in (None, github_id):
        await _make_way(db, repo, held.github_id)
    earlier = GitHubRepo.github_id == github_id, GitHubRepo.repo != repo
    names = list(await db.scalars(select(GitHubRepo.repo).where(*earlier)))
    coming = select(Pull.number).where(Pull.repo.in_(names))
    # Stored under this name without anyone knowing whose they are: they stay,
    # unless a pull request that is certain needs the number.
    await db.execute(
        update(Pull)
        .where(Pull.repo == repo, Pull.number.in_(coming.scalar_subquery()))
        .values(repo=UNKNOWN_REPO + Pull.pull_id, url="")
    )
    moved = await db.scalars(
        update(Pull)
        .where(Pull.repo.in_(names))
        .values(repo=repo, url=literal(f"https://{repo}/pull/") + cast(Pull.number, Text))
        .returning(Pull.pull_id)
    )
    moved_ids = list(moved)
    await db.execute(update(GitHubRepo).where(*earlier).values(installed=False, error=None))
    new = insert(GitHubRepo).values(repo=repo, github_id=github_id, installed=True)
    await db.execute(
        new.on_conflict_do_update(
            index_elements=[GitHubRepo.repo],
            set_={"github_id": github_id, "installed": True, "error": None, "read_at": None},
        )
    )
    await announce(db, moved_ids)
    await refile(db, repo)


async def _make_way(db: AsyncSession, repo: str, github_id: int | None) -> None:
    """GitHub gave the name ``repo`` to another repository: what is stored of
    the one that had it waits under a stand-in for its name, until the
    installation says what it is called now."""
    # Without a link: it would open the other repository's pull request.
    # "#": no task's id or pull request's, which other stand-ins are made of.
    stand_in = f"{UNKNOWN_REPO}#{github_id}"
    moved = await db.scalars(
        update(Pull).where(Pull.repo == repo).values(repo=stand_in, url="").returning(Pull.pull_id)
    )
    if moved_ids := list(moved):
        await db.execute(
            insert(GitHubRepo)
            .values(repo=stand_in, github_id=github_id, installed=False)
            .on_conflict_do_nothing(index_elements=[GitHubRepo.repo])
        )
        await announce(db, moved_ids)
