"""The review page of a pull request, for the panel (the human
principal only).

The routes are thin: the rules, the GitHub calls and the audit rows live in
``beacon.reviews``; ``DomainError`` becomes the HTTP status in ``main.py``
(GitHub's failures: 502 with GitHub's safe message). Every route needs the
login cookie; a machine's token is refused like no credential at all.
"""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict

from beacon.api.deps import CurrentUser, Db, GitHubDep, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.api.pulls import PullOut
from beacon.domain.checks import CheckState, CiReport, CiSource, CiState
from beacon.domain.reviews import (
    BriefStatus,
    CommentAuthor,
    CommentSide,
    CommentState,
    Diff,
    FindingState,
    ReviewEvent,
    ReviewState,
    RunBrief,
    RunState,
    RunStatus,
    Severity,
    run_state,
)
from beacon.errors import BadGateway
from beacon.github.client import MAX_PR_FILES, PrFile
from beacon.models import CodeReview, ReviewComment, ReviewRun
from beacon.reviews import consult, drafts, findings, merge, run_rows, runs, service, submit
from beacon.reviews.brief import Brief
from beacon.reviews.consult import ConsultIn
from beacon.reviews.drafts import DraftEdit, DraftIn, DraftView
from beacon.reviews.findings import DismissIn
from beacon.reviews.submit import SubmitIn

router = APIRouter(prefix="/pulls", tags=["reviews"], dependencies=[CurrentUser])


class CommentableLines(BaseModel):
    """The line numbers GitHub accepts a comment on, per side of the diff."""

    LEFT: list[int]
    RIGHT: list[int]


class FileOut(BaseModel):
    path: str
    previous_path: str | None
    # GitHub's: added, removed, modified, renamed, copied, changed, unchanged.
    status: str
    additions: int
    deletions: int
    # The file's unified diff, shown as text; None for a binary file or a
    # diff too large for GitHub to show.
    patch: str | None
    # Why there is no patch: "binary" or "too_large" (GitHub does not show
    # the diff). None when there is a patch, and for a change without a diff
    # (a pure rename).
    no_patch: Literal["binary", "too_large"] | None
    commentable: CommentableLines

    @classmethod
    def build(cls, file: PrFile) -> "FileOut":
        lines = service.commentable(file)
        return cls(
            path=file.path,
            previous_path=file.previous_path,
            status=file.status,
            additions=file.additions,
            deletions=file.deletions,
            patch=file.patch,
            no_patch=_no_patch(file),
            commentable=CommentableLines(
                LEFT=sorted(lines[CommentSide.LEFT]), RIGHT=sorted(lines[CommentSide.RIGHT])
            ),
        )


def _no_patch(file: PrFile) -> Literal["binary", "too_large"] | None:
    """GitHub sends no patch for a binary file (it counts no lines for it) and
    for a diff too large to show (it counts lines). GitHub gives no sure sign
    of a binary file, so "binary" is a guess from the counts: an empty added
    or removed file and a pure mode change look the same. A pure rename is
    left out (``None``)."""
    if file.patch is not None:
        return None
    if file.additions + file.deletions > 0:
        return "too_large"
    return "binary" if file.status in ("added", "modified", "removed") else None


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    comment_id: str
    # The head commit the line refers to.
    commit_sha: str
    path: str
    line: int
    side: CommentSide
    # Shown as text (markdown source), never as HTML.
    body: str
    # reviewer_model: a submitted comment from when a model drafted some.
    author_kind: CommentAuthor
    state: CommentState
    # The review it was submitted with.
    review_id: str | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    # On a commit that is no longer the pull request's head: its line may
    # point at other code now, so it is never submitted.
    outdated: bool = False

    @classmethod
    def build(cls, row: ReviewComment, head_sha: str | None) -> "CommentOut":
        out = cls.model_validate(row)
        out.outdated = row.commit_sha != head_sha
        return out


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    review_id: str
    commit_sha: str
    event: ReviewEvent
    body: str | None
    # pending: on its way to GitHub (one per pull request at a time).
    state: ReviewState
    github_review_id: int | None
    github_url: str | None
    # Why GitHub refused it (state failed).
    error: str | None
    created_at: datetime
    submitted_at: datetime | None


class RunOut(BaseModel):
    """One reviewer over one commit, on one of the operator's machines."""

    model_config = ConfigDict(from_attributes=True)

    run_id: str
    commit_sha: str
    # The branch the changes go into; None for one from before it was kept.
    base_branch: str | None
    # As OMP names it, its provider first.
    model: str
    # What it has of the brief; None: a run of the review model that read file
    # by file, from before runs had findings: history only.
    brief: RunBrief | None
    # The stored status, or "superseded" for a done run that read an older
    # commit than the pull request's head.
    status: RunState
    # It failed, and its reviewer has finished a later run over the same
    # changes: it no longer counts against them.
    replaced: bool = False
    # What a queued run waits for, in words.
    waits_for: str | None = None
    # Where it runs or ran; None while it waits.
    machine: str | None = None
    error: str | None
    # What the machine reported; None: nothing (yet).
    seconds: int | None
    cost_usd: float | None
    tokens: dict[str, int] | None
    tool_calls: int | None
    # Calls the guard on the machine refused.
    blocked_calls: int | None
    created_at: datetime
    # When its machine began.
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def build(
        cls,
        run: ReviewRun,
        machine: str | None,
        now: Diff,
        missing: str | None,
        *,
        replaced: bool = False,
    ) -> "RunOut":
        out = cls.model_validate(run)
        out.status = run_state(RunStatus(run.status), run.diff, now)
        out.replaced = replaced
        out.waits_for = runs.waits_for(run, missing)
        out.machine = machine if out.waits_for is None else None
        return out


class FindingOut(BaseModel):
    """A defect a run reports. Title, file and failure are a model's words
    about other people's code: shown as text."""

    model_config = ConfigDict(from_attributes=True)

    finding_id: str
    run_id: str
    severity: Severity
    title: str
    file: str
    # In the file as the run read it; 0: the whole file.
    line: int
    # The input or state, what happens and what should happen.
    failure: str
    state: FindingState
    # Why the operator dismissed it.
    reason: str | None
    dismissed_at: datetime | None
    # The last review it was sent to GitHub with.
    review_id: str | None


class BriefOut(BaseModel):
    """What the reviewers of the present changes are told beforehand. A model's
    words over the description and the repository's rules: shown as text."""

    # open: it is being written.
    status: BriefStatus
    content: Brief | None
    # Why there is none (status failed).
    error: str | None


class StartOut(BaseModel):
    """Whether a review can be started now."""

    available: bool
    # Why not: the words a start would be refused with (409). None when available.
    reason: str | None
    # Why it would have to wait for a machine; None when one is connected.
    waits_for: str | None


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # single: one reviewer with the brief; full: that, the same one without
    # it, and a second model without it.
    kind: runs.ReviewKind


class MergeOut(BaseModel):
    """Whether the pull request can be merged from Beacon now."""

    available: bool
    # Why not: the words a merge would be refused with (409). None when available.
    reason: str | None


class CheckOut(BaseModel):
    """One check of the head commit. The name is other people's text."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    state: CheckState
    # None: which checks the base branch requires could not be read.
    required: bool | None
    # A page on the GitHub host.
    url: str


class CiOut(BaseModel):
    """The checks of the head commit the page shows, read live from GitHub."""

    # unknown: they could not all be read, so nothing says they passed.
    state: CiState
    # A required check failed or has not finished: Merge is not offered.
    blocking: bool
    # Required ones first.
    checks: list[CheckOut]
    # What GitHub did not let Beacon read (the App's permissions, an error).
    unread: list[CiSource]

    @classmethod
    def build(cls, report: CiReport) -> "CiOut":
        return cls(
            state=report.state,
            blocking=report.refusal is not None,
            checks=[CheckOut.model_validate(c) for c in report.checks],
            unread=sorted(report.unread),
        )


class ActivityOut(BaseModel):
    """What Beacon itself holds of the review, read from the database alone
    (no call to GitHub): for polling while a review is open."""

    # Drafts and submitted comments, oldest first; discarded ones are left out.
    # ``outdated`` is judged against the head commit Beacon last saw.
    comments: list[CommentOut]
    # Newest first, the last 20.
    reviews: list[ReviewOut]
    runs: list[RunOut]
    # Of the finished runs over one diff, the worst first: the present one, or,
    # while it has none, the newest that was reviewed.
    findings: list[FindingOut]
    # They are of another head commit or base branch than the pull request's now.
    findings_outdated: bool
    # The brief of the present changes; None: nobody asked for one.
    brief: BriefOut | None
    start: StartOut


class ReviewPageOut(ActivityOut):
    pr: PullOut
    files: list[FileOut]
    # True when the pull request may have more files than Beacon reads.
    files_cut: bool
    # None: the pull request is merged or closed, so its checks are not read.
    ci: CiOut | None
    # Merge is offered once the newest review approves the current head.
    merge: MergeOut
    # The session a question goes to (the last one that held the pull request's
    # task); None: no task, or nobody held it yet.
    consult_session_id: str | None


class ConsultOut(BaseModel):
    session_id: str
    # The operator reply that carries the question (a directive id).
    message_id: str


def _comment_out(view: DraftView) -> CommentOut:
    return CommentOut.build(view.comment, view.head_sha)


def _held(
    comments: list[ReviewComment], reviews: list[CodeReview], found: runs.Reviews, now: Diff
) -> dict[str, Any]:
    """The fields of ``ActivityOut``, judged against the changes ``now``."""
    brief = found.brief
    return {
        "comments": [CommentOut.build(c, now.head_sha) for c in comments],
        "reviews": [ReviewOut.model_validate(r) for r in reviews],
        "runs": [
            RunOut.build(run, machine, now, found.missing_machine, replaced=replaced)
            for run, machine, replaced in found.runs
        ],
        "findings": [FindingOut.model_validate(f) for f in found.findings],
        "findings_outdated": found.findings_outdated,
        "brief": None if brief is None else BriefOut.model_validate(brief, from_attributes=True),
        "start": StartOut(
            available=found.refusal is None,
            reason=found.refusal,
            waits_for=found.missing_machine,
        ),
    }


@router.get("/{pull_id}/review")
async def get_review(
    pull_id: UrlText, db: Db, settings: SettingsDep, github: GitHubDep
) -> ReviewPageOut:
    """The pull request's files, read live from GitHub, with Beacon's drafts,
    submitted reviews, runs and findings. 409 when GitHub is off; 502 when
    GitHub fails."""
    page = await service.page(db, settings, github, pull_id)
    await db.commit()
    now = Diff(page.head_sha, page.base_branch)
    found = await runs.reviews_of(db, settings, page.pull, now)
    not_mergeable = merge.refusal(
        page.pull,
        page.task,
        merge.newest_submitted(page.reviews),
        await run_rows.open_high(db, pull_id, now),
        None if page.ci is None else page.ci.refusal,
    )
    pull = PullOut.build(page.pull, None if page.task is None else page.task.task_id)
    # What was read with the files, not what the sync may have stored since.
    pull.head_sha, pull.base_branch = page.head_sha, page.base_branch
    return ReviewPageOut(
        **_held(page.comments, page.reviews, found, now),
        pr=pull,
        files=[FileOut.build(f) for f in page.files],
        files_cut=len(page.files) >= MAX_PR_FILES,
        ci=None if page.ci is None else CiOut.build(page.ci),
        merge=MergeOut(available=not_mergeable is None, reason=not_mergeable),
        consult_session_id=page.consult_session_id,
    )


@router.get("/{pull_id}/review/activity")
async def get_activity(pull_id: UrlText, db: Db, settings: SettingsDep) -> ActivityOut:
    """The comments, submitted reviews, runs and findings, from Beacon's
    database only: cheap enough to poll while a review is open (the page reads
    GitHub on every view). A comment is ``outdated`` against the head commit
    Beacon last saw; the page's view refreshes it. 404 for an unknown pull
    request."""
    held = await service.activity(db, pull_id)
    now = held.pull.diff
    found = await runs.reviews_of(db, settings, held.pull, now)
    return ActivityOut(**_held(held.comments, held.reviews, found, now))


@router.post("/{pull_id}/review/comments", status_code=status.HTTP_201_CREATED)
async def add_draft(
    pull_id: UrlText,
    body: DraftIn,
    db: Db,
    settings: SettingsDep,
    github: GitHubDep,
    actor: HumanPrincipal,
) -> CommentOut:
    """A draft on the pull request's current head commit. 422 when GitHub
    would refuse the line (not in the file's diff, or not on that side)."""
    view = await drafts.add_draft(db, actor, github, pull_id, body, settings=settings)
    await db.commit()
    return _comment_out(view)


@router.patch("/{pull_id}/review/comments/{comment_id}")
async def edit_draft(
    pull_id: UrlText, comment_id: UrlText, body: DraftEdit, db: Db, actor: HumanPrincipal
) -> CommentOut:
    """Change a draft's text; 409 for a submitted or discarded comment."""
    view = await drafts.edit_draft(db, actor, pull_id, comment_id, body.body)
    await db.commit()
    return _comment_out(view)


@router.delete("/{pull_id}/review/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_draft(
    pull_id: UrlText, comment_id: UrlText, db: Db, actor: HumanPrincipal
) -> None:
    """Discard a draft; 409 for a submitted or discarded comment."""
    await drafts.discard_draft(db, actor, pull_id, comment_id)
    await db.commit()


@router.post("/{pull_id}/review/submit")
async def submit_review(
    pull_id: UrlText,
    body: SubmitIn,
    db: Db,
    settings: SettingsDep,
    github: GitHubDep,
    actor: HumanPrincipal,
) -> ReviewOut:
    """Post the drafts of the head commit the page showed as one GitHub review.
    A refusal is stored (state failed, the drafts stay) and answered 502
    with GitHub's reason; 409 while another submit of this one is in flight,
    when the head commit or the base branch is another one by now, and for an
    approval while a review has a high finding open (nothing is sent)."""
    review: CodeReview = await submit.submit(db, actor, github, pull_id, body, settings=settings)
    await db.commit()
    if review.state == ReviewState.FAILED.value:
        raise BadGateway(review.error or "GitHub refused the review")
    return ReviewOut.model_validate(review)


@router.post("/{pull_id}/review/merge", status_code=status.HTTP_204_NO_CONTENT)
async def merge_pull(
    pull_id: UrlText,
    body: merge.MergeIn,
    db: Db,
    settings: SettingsDep,
    github: GitHubDep,
    actor: HumanPrincipal,
) -> None:
    """Merge the pull request the operator approved in Beacon; its task, if
    it has one, goes to done. 409 when the pull request is not open, its head
    or base branch is not the one the page showed, the newest review does not
    approve it, or its task is not in review; 502 when GitHub refuses (a conflict, branch
    protection, a push in the last moment)."""
    await merge.merge(db, actor, github, pull_id, body, settings=settings)
    await db.commit()


@router.post("/{pull_id}/review/consult", status_code=status.HTTP_201_CREATED)
async def ask_session(
    pull_id: UrlText, body: ConsultIn, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> ConsultOut:
    """Ask the session that last held the pull request's task about a file (and
    a line), or, without a path, about the whole pull request: an operator
    reply, delivered with the session's next hook. 409 when there is no task,
    no session ever held it or replies are switched off."""
    reply = await consult.consult(db, actor, pull_id, body, settings=settings)
    await db.commit()
    return ConsultOut(session_id=reply.session_id, message_id=reply.directive_id)


@router.post("/{pull_id}/review/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_review(
    pull_id: UrlText, body: StartIn, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> list[RunOut]:
    """Start a review of the pull request's head on one of the operator's
    machines. It waits while none is connected or none has room. 409 when
    GitHub or the agents are off, the pull request is merged, or a review of it
    is open."""
    started = await runs.start(db, actor, pull_id, body.kind, settings=settings)
    await db.commit()
    missing = await runs.missing_machine(db, settings)
    return [RunOut.build(run, None, run.diff, missing) for run in started]


@router.post("/{pull_id}/review/findings/{finding_id}/dismiss")
async def dismiss_finding(
    pull_id: UrlText, finding_id: UrlText, body: DismissIn, db: Db, actor: HumanPrincipal
) -> FindingOut:
    """Say that a finding does not hold, or is accepted. 422 for a high one
    without a reason."""
    finding = await findings.dismiss(db, actor, pull_id, finding_id, body)
    await db.commit()
    return FindingOut.model_validate(finding)


@router.post("/{pull_id}/review/findings/{finding_id}/reopen")
async def reopen_finding(
    pull_id: UrlText, finding_id: UrlText, db: Db, actor: HumanPrincipal
) -> FindingOut:
    """Take a dismissal back."""
    finding = await findings.reopen(db, actor, pull_id, finding_id)
    await db.commit()
    return FindingOut.model_validate(finding)
