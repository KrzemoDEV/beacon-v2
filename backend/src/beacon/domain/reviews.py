"""The code-review flow's closed vocabularies (docs/github.md).

Every task of a project with a repository works on its own branch,
``beacon/<task_id>``, cut from the task's ``base_branch``; the agent pushes it
and opens a pull request (the Beacon GitHub App opens one if it did not). The
operator reviews it, like every other pull request the App can see, on its
review page. Drafts of review comments live in Beacon until the operator
submits them to GitHub as one review.

Here, apart from the services, because the database's CHECK constraints are
built from these names too: the models module must not import services.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

# Every task branch starts with this, so Beacon's branches are easy to tell
# apart (and to protect or clean up) on the repository.
WORK_BRANCH_PREFIX = "beacon/"

# A branch name Beacon accepts from the operator or the model: git's own
# rules (git check-ref-format), narrowed to plain characters. No leading "-"
# (it would read as a flag), no "..", "//", "@{", a leading or trailing "/",
# a trailing "." or ".lock", and at most 200 characters.
_BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,200}")


def valid_branch(name: str) -> bool:
    if not _BRANCH.fullmatch(name):
        return False
    if name.startswith(("-", "/", ".")) or name.endswith(("/", ".", ".lock")):
        return False
    return ".." not in name and "//" not in name and "/." not in name


def work_branch(task_id: str) -> str:
    """The branch a task's work lands on."""
    return f"{WORK_BRANCH_PREFIX}{task_id}"


# The repository of a pull request Beacon has records of and cannot name: one
# from before pull requests had their own table whose task had moved to
# another repository, or one whose name GitHub gave to another repository. No
# normalised remote looks like it, so it never meets a real pull request.
UNKNOWN_REPO = "unknown/"


class PrState(StrEnum):
    OPEN = "open"
    CLOSED = "closed"  # closed without merging
    MERGED = "merged"


class ReviewEvent(StrEnum):
    """What a submitted review says (GitHub's own names)."""

    COMMENT = "COMMENT"
    REQUEST_CHANGES = "REQUEST_CHANGES"
    APPROVE = "APPROVE"


class CommentSide(StrEnum):
    """Which side of the diff a comment's line is on (GitHub's names):
    LEFT is the base (a deleted or unchanged line's old number), RIGHT the
    head (an added or unchanged line's new number)."""

    LEFT = "LEFT"
    RIGHT = "RIGHT"


class CommentState(StrEnum):
    DRAFT = "draft"  # in Beacon only; editable
    SUBMITTED = "submitted"  # sent to GitHub as part of a review
    DISCARDED = "discarded"  # dropped by the operator; kept for the record


class CommentAuthor(StrEnum):
    HUMAN = "human"  # the operator
    # A model's comment that was submitted while a model drafted comments
    # (before migration 0051); nothing writes one any more.
    MODEL = "reviewer_model"


class ReviewState(StrEnum):
    # Claimed before the call to GitHub: at most one per pull request at a time (a
    # partial unique index), so two clicks never post two reviews.
    PENDING = "pending"
    SUBMITTED = "submitted"
    FAILED = "failed"


class RunStatus(StrEnum):
    """A run: one reviewer over one head commit, on one of the operator's machines."""

    QUEUED = "queued"  # waiting for the brief, or for a machine
    RUNNING = "running"  # sent to a machine
    DONE = "done"
    FAILED = "failed"


class RunState(StrEnum):
    """How the API reports a run: its stored ``RunStatus``, or ``superseded``
    for a done run over other changes than the pull request's present ones.
    Computed when shown, never stored."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class Diff:
    """What a review is of: a head commit against the branch it goes into.
    When either moves, the changes are other ones."""

    head_sha: str
    # None: of a review from before it was kept; it is no pull request's now.
    base_branch: str | None


def run_state(status: RunStatus, read: Diff, now: Diff) -> RunState:
    """``status`` of a run over ``read`` while the pull request is at ``now``.
    A failed run stays failed: it did not finish a review that newer changes
    could have outdated."""
    if status is RunStatus.DONE and read != now:
        return RunState.SUPERSEDED
    return RunState(status.value)


class RunBrief(StrEnum):
    """What a run has of the brief of its commit."""

    WITHOUT = "without"  # it reviews without one on purpose
    WAITING = "waiting"  # the brief is being written; the run is queued
    WITH = "with"
    MISSING = "missing"  # it should have had one, and none could be written


class BriefStatus(StrEnum):
    """The writing of a brief."""

    OPEN = "open"
    DONE = "done"
    FAILED = "failed"


class Severity(StrEnum):
    """How bad a finding is, in the reviewer's words (docs/github.md)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FindingState(StrEnum):
    OPEN = "open"
    DISMISSED = "dismissed"  # by the operator, for a high one with a reason
