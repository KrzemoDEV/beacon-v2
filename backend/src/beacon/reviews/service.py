"""The review page of a pull request, and what every review action shares:
the pull request, read from GitHub and written back.

**GitHub is read live.** The page's files come from GitHub on every view,
and what GitHub says about the pull request (its state, its head commit) is
written back onto its row (``github.pulls``). Like ``github.sync``, no
transaction (or row lock) is open while GitHub answers: the row is read, the
read transaction ends, GitHub is called, then the writes happen in a new short
transaction that the caller commits. Nothing here commits.

A pull request may have a task, the one whose branch it comes from; it is
reviewed the same without one.
"""

import re
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Annotated, Final

from pydantic import AfterValidator, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import Principal
from beacon.board import leases, tasks
from beacon.config import Settings
from beacon.domain.checks import CiReport
from beacon.domain.diffs import commentable_lines
from beacon.domain.reviews import UNKNOWN_REPO, CommentSide, CommentState, Diff, PrState
from beacon.errors import BadGateway, Conflict, Forbidden, NotFound
from beacon.github import ci, pulls
from beacon.github.client import GitHubClient, GitHubError, PrFile, PullRequest
from beacon.models import (
    Assignment,
    CodeReview,
    GitHubRepo,
    Pull,
    ReviewComment,
    Task,
)

MAX_BODY_CHARS: Final = 10_000
MAX_PATH_CHARS: Final = 1_000
# The largest line number a hunk header can carry (domain/diffs.py reads
# nine digits at most).
MAX_LINE: Final = 999_999_999
# The page lists the newest submitted reviews; older ones stay in the database.
# Comments: every draft and submitted one, up to a number no review reaches.
MAX_LISTED_REVIEWS: Final = 20
MAX_LISTED_COMMENTS: Final = 1_000

GITHUB_OFF: Final = "GitHub is off (BEACON_GITHUB_ENABLED): there is no pull request to review"
PULL_MERGED: Final = "the pull request is merged: there is nothing left to review"
HEAD_MOVED: Final = (
    "the pull request has other commits than the ones you were shown: nothing was sent; "
    "read it again first"
)
BASE_MOVED: Final = (
    "the pull request goes into another branch than the one you were shown: nothing was sent; "
    "read it again first"
)
KEEPS_MOVING: Final = "the pull request changed while Beacon read it from GitHub; try again"
REPO_UNKNOWN: Final = (
    "Beacon does not know which repository this pull request is in, so it cannot be read "
    "from GitHub; its reviews and comments are kept"
)
NAME_REUSED: Final = (
    "the repository's name belongs to another repository on GitHub now; "
    "Beacon looks for the new name with its next sync"
)

# Control characters (line breaks included) have no place in a file path.
_PATH_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _comment_text(value: str) -> str:
    """A comment's text is markdown for GitHub, kept as written; only NUL
    (Postgres cannot store it) and blank text are refused."""
    if "\x00" in value:
        raise ValueError("text must not contain NUL characters")
    if not value.strip():
        raise ValueError("text must not be blank")
    return value


def _file_path(value: str) -> str:
    if _PATH_CONTROL.search(value):
        raise ValueError("a file path must not contain control characters")
    return value


CommentBody = Annotated[
    str, Field(min_length=1, max_length=MAX_BODY_CHARS), AfterValidator(_comment_text)
]
FilePath = Annotated[
    str, Field(min_length=1, max_length=MAX_PATH_CHARS), AfterValidator(_file_path)
]
LineNumber = Annotated[int, Field(ge=1, le=MAX_LINE)]
CommitSha = Annotated[str, Field(min_length=1, max_length=64)]
BaseBranch = Annotated[str, Field(min_length=1, max_length=pulls.MAX_BRANCH_CHARS)]


@dataclass(frozen=True, slots=True)
class PrRef:
    """Which pull request a review is of, read before any GitHub call."""

    pull_id: str
    repo: str
    number: int
    # GitHub's id of the repository; None: the sync has not seen it yet.
    repo_id: int | None


@dataclass(frozen=True, slots=True)
class PullView:
    """A pull request as GitHub just described it, and its task if it has one."""

    pull: Pull
    task: Task | None


@dataclass(frozen=True, slots=True)
class ReviewPage:
    pull: Pull
    # The commit and the base branch the page shows, which the operator's
    # verdict is about. The stored row may be ahead: the sync can write a push
    # made meanwhile.
    head_sha: str
    base_branch: str
    task: Task | None
    files: list[PrFile]
    # The checks of the head commit, read live.
    ci: CiReport | None
    comments: list[ReviewComment]
    reviews: list[CodeReview]
    # The session that last held the task: the one a question goes to.
    consult_session_id: str | None


@dataclass(frozen=True, slots=True)
class ReviewActivity:
    """What Beacon holds of a pull request's review: no GitHub involved."""

    pull: Pull
    comments: list[ReviewComment]
    reviews: list[CodeReview]


def check_human(actor: Principal) -> None:
    if actor.kind != "human":
        raise Forbidden("only the operator reviews code")


def commentable(file: PrFile) -> dict[CommentSide, set[int]]:
    """The lines of ``file`` GitHub accepts a comment on; none without a patch
    (a binary file, or a diff too large for GitHub to show)."""
    return commentable_lines(file.patch or "")


# --- the pull request ---------------------------------------------------------------------


async def find_pull(db: AsyncSession, pull_id: str) -> Pull:
    """
    Raises:
        NotFound: no such pull request.
    """
    pull = await db.get(Pull, pull_id, populate_existing=True)
    if pull is None:
        raise NotFound(f"no pull request {pull_id!r}")
    return pull


def check_known(pull: Pull) -> None:
    """
    Raises:
        Conflict: Beacon cannot say which repository the pull request is in.
    """
    if pull.repo.startswith(UNKNOWN_REPO):
        raise Conflict(REPO_UNKNOWN, code="repository_unknown")


async def pr_ref(db: AsyncSession, settings: Settings, pull_id: str) -> PrRef:
    """Where the pull request is, read in a transaction that is then ended, so
    nothing is held while GitHub answers.

    Raises:
        Conflict: GitHub is off, or the pull request's repository is not known.
        NotFound: no such pull request.
    """
    if not settings.github_enabled:
        raise Conflict(GITHUB_OFF, code="github_off")
    pull = await find_pull(db, pull_id)
    check_known(pull)
    repo = await db.get(GitHubRepo, pull.repo, populate_existing=True)
    ref = PrRef(
        pull_id=pull.pull_id,
        repo=pull.repo,
        number=pull.number,
        repo_id=None if repo is None else repo.github_id,
    )
    await db.rollback()
    return ref


async def from_github[T](call: Awaitable[T]) -> T:
    """``call``'s answer; GitHub's failure as a 502 with its safe message."""
    try:
        return await call
    except GitHubError as exc:
        raise BadGateway(exc.message) from exc


async def read_pull(client: GitHubClient, ref: PrRef) -> PullRequest:
    """The pull request as GitHub has it now.

    Raises:
        BadGateway: GitHub failed, or the repository's name belongs to another
            one now, whose pull request with this number is a different one.
    """
    found = await from_github(client.get_pull(ref.repo, ref.number))
    if ref.repo_id is not None and found.repo_id != ref.repo_id:
        raise BadGateway(NAME_REUSED)
    return found


def check_shown(found: PullRequest, head_sha: str, base_branch: str) -> None:
    """The diff the operator was shown is still the pull request's: the same
    head commit, against the same base branch.

    Raises:
        Conflict: the author pushed, or sent it to another branch.
    """
    if found.head_sha != head_sha:
        raise Conflict(HEAD_MOVED, code="head_moved")
    if found.base_ref != base_branch:
        raise Conflict(BASE_MOVED, code="base_moved")


async def read_with_files(client: GitHubClient, ref: PrRef) -> tuple[PullRequest, list[PrFile]]:
    """The pull request and the files of that very diff. GitHub gives them in
    two answers, so the pull request is read again after the files, and both
    once more when it changed in between.

    Raises:
        BadGateway: as ``read_pull``, or its head or base moved both times.
    """
    before = await read_pull(client, ref)
    for _ in range(2):
        files = await from_github(client.pull_files(ref.repo, ref.number))
        after = await read_pull(client, ref)
        same_diff = (before.head_sha, before.base_ref) == (after.head_sha, after.base_ref)
        # ``updated_at`` too: a push that was taken back leaves the same head.
        if same_diff and before.updated_at == after.updated_at:
            return after, files
        before = after
    if not same_diff:
        raise BadGateway(KEEPS_MOVING)
    return after, files


async def read_checks(client: GitHubClient, ref: PrRef, found: PullRequest) -> CiReport | None:
    """The checks of the head commit; None for a merged or closed pull request.
    GitHub no longer ties its workflow runs to it, so replaced runs would count
    again, and what was last read while it was open is what stays."""
    if found.state is not PrState.OPEN:
        return None
    return await ci.report(client, ref.repo, ref.number, found.head_sha, found.base_ref)


async def keep_checks(
    db: AsyncSession, ref: PrRef, found: PullRequest, checks: CiReport | None
) -> None:
    """Keep what was just read for the list (the caller commits)."""
    if checks is None:
        return
    diff = Diff(found.head_sha, found.base_ref)
    if await pulls.store_ci(db, ref.pull_id, diff, checks):
        await pulls.announce(db, [ref.pull_id])


async def refresh(db: AsyncSession, ref: PrRef, found: PullRequest) -> PullView:
    """The pull request and its task, locked, with what GitHub just said
    written down (announced when it changed; the caller commits)."""
    # The task first, then the pull request: the order the sync locks them in.
    task = await db.scalar(
        select(Task)
        .where(Task.pull_id == ref.pull_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    changed = await pulls.update_one(db, ref.pull_id, found)
    if changed:
        await pulls.announce(db, [ref.pull_id])
    # A merged pull request ends the review: the task goes to done.
    if task is not None and (await leases.finish_merged(db, task) or changed):
        await tasks.announce(db, task)
    return PullView(await find_pull(db, ref.pull_id), task)


# --- the page ---------------------------------------------------------------------------


async def page(
    db: AsyncSession, settings: Settings, client: GitHubClient, pull_id: str
) -> ReviewPage:
    """The review page: the pull request and its files from GitHub, and
    Beacon's comments and submitted reviews (the caller commits the
    refreshed row).

    Raises:
        Conflict, NotFound: as ``pr_ref``.
        BadGateway: GitHub failed, or the pull request kept changing.
    """
    ref = await pr_ref(db, settings, pull_id)
    found, files = await read_with_files(client, ref)
    checks = await read_checks(client, ref, found)
    view = await refresh(db, ref, found)
    await keep_checks(db, ref, found, checks)
    return ReviewPage(
        pull=view.pull,
        head_sha=found.head_sha,
        base_branch=found.base_ref,
        task=view.task,
        files=files,
        ci=checks,
        comments=await _comments(db, pull_id),
        reviews=await _reviews(db, pull_id),
        consult_session_id=(
            None if view.task is None else await last_session(db, view.task.task_id)
        ),
    )


async def activity(db: AsyncSession, pull_id: str) -> ReviewActivity:
    """The comments and submitted reviews, from the database alone.

    Raises:
        NotFound: no such pull request.
    """
    return ReviewActivity(
        pull=await find_pull(db, pull_id),
        comments=await _comments(db, pull_id),
        reviews=await _reviews(db, pull_id),
    )


async def _comments(db: AsyncSession, pull_id: str) -> list[ReviewComment]:
    rows = await db.scalars(
        select(ReviewComment)
        .where(
            ReviewComment.pull_id == pull_id,
            ReviewComment.state != CommentState.DISCARDED.value,
        )
        .order_by(ReviewComment.created_at, ReviewComment.comment_id)
        .limit(MAX_LISTED_COMMENTS)
    )
    return list(rows)


async def _reviews(db: AsyncSession, pull_id: str) -> list[CodeReview]:
    rows = await db.scalars(
        select(CodeReview)
        .where(CodeReview.pull_id == pull_id)
        .order_by(CodeReview.created_at.desc(), CodeReview.review_id.desc())
        .limit(MAX_LISTED_REVIEWS)
    )
    return list(rows)


async def last_session(db: AsyncSession, task_id: str) -> str | None:
    """The session of the task's most recent assignment."""
    return await db.scalar(
        select(Assignment.session_id)
        .where(Assignment.task_id == task_id)
        .order_by(Assignment.claimed_at.desc(), Assignment.assignment_id.desc())
        .limit(1)
    )
