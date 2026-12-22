"""The review page of a task's pull request, for the panel (the human
principal only).

The routes are thin: the rules, the GitHub calls and the audit rows live in
``beacon.reviews``; ``DomainError`` becomes the HTTP status in ``main.py``
(GitHub's failures: 502 with GitHub's safe message). Every route needs the
login cookie; a machine's token is refused like no credential at all.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field

from beacon.ai import roles
from beacon.api.deps import CurrentUser, Db, GitHubDep, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.domain.reviews import (
    CommentAuthor,
    CommentSide,
    CommentState,
    PrState,
    ReviewEvent,
    ReviewState,
    RunState,
    RunStatus,
    Verdict,
    first_sentence,
    run_state,
)
from beacon.errors import BadGateway
from beacon.github.client import MAX_PR_FILES, PrFile, PullRequest
from beacon.models import CodeReview, ReviewComment, ReviewRun
from beacon.reviews import consult, drafts, jobs, merge, service, submit
from beacon.reviews.consult import ConsultIn
from beacon.reviews.drafts import DraftEdit, DraftIn, DraftView
from beacon.reviews.run_rows import Plan, SkippedFile
from beacon.reviews.submit import SubmitIn

router = APIRouter(prefix="/tasks", tags=["reviews"], dependencies=[CurrentUser])


class PullOut(BaseModel):
    number: int
    url: str
    state: PrState
    head_sha: str
    # When it was merged; None unless the state is merged.
    merged_at: datetime | None

    @classmethod
    def build(cls, pull: PullRequest) -> "PullOut":
        return cls(
            number=pull.number,
            url=pull.url,
            state=pull.state,
            head_sha=pull.head_sha,
            merged_at=pull.merged_at,
        )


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
    comment_id: str
    pr_number: int
    # The head commit the line refers to.
    commit_sha: str
    path: str
    line: int
    side: CommentSide
    # Shown as text (markdown source), never as HTML.
    body: str
    # The model's quote of the code the comment relies on; None for the
    # operator's drafts. Text, like the body.
    evidence: str | None
    author_kind: CommentAuthor
    # The model run that drafted it.
    run_id: str | None
    state: CommentState
    # The review it was submitted with.
    review_id: str | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    # On a commit that is no longer the pull request's head: its line may
    # point at other code now, so it is never submitted.
    outdated: bool
    # The finding's short name: the review model's title, or, for a model
    # draft from before titles, the first sentence of its body. None for the
    # operator's own drafts. Text, like the body.
    title: str | None

    @classmethod
    def build(cls, row: ReviewComment, head_sha: str | None) -> "CommentOut":
        return cls(
            comment_id=row.comment_id,
            pr_number=row.pr_number,
            commit_sha=row.commit_sha,
            path=row.path,
            line=row.line,
            side=CommentSide(row.side),
            body=row.body,
            evidence=row.evidence,
            author_kind=CommentAuthor(row.author_kind),
            run_id=row.run_id,
            state=CommentState(row.state),
            review_id=row.review_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            submitted_at=row.submitted_at,
            outdated=row.commit_sha != head_sha,
            title=_title(row),
        )


def _title(row: ReviewComment) -> str | None:
    if row.title is not None:
        return row.title
    return first_sentence(row.body) if row.author_kind == CommentAuthor.MODEL.value else None


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    review_id: str
    pr_number: int
    commit_sha: str
    event: ReviewEvent
    body: str | None
    # pending: on its way to GitHub (one per task at a time).
    state: ReviewState
    github_review_id: int | None
    github_url: str | None
    # Why GitHub refused it (state failed).
    error: str | None
    created_at: datetime
    submitted_at: datetime | None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    pr_number: int
    # The head commit the model read (its drafts anchor to it).
    commit_sha: str
    model: str
    # The stored status, or "superseded" for a done run that read an older
    # commit than the pull request's head (as far as the answer knows it).
    status: RunState
    # The model's summary, shown as text; None while the run is open (the
    # column then holds the steps' notes for the last one: reviews/jobs.py).
    summary: str | None
    # Whether the model would merge; None while the run is open, for a failed
    # run, a run where the model was not called, and runs from before verdicts.
    verdict: Verdict | None
    error: str | None
    comment_count: int
    # Progress: one step per changed file the model reviews, plus one over
    # the whole pull request. None until the run has read its files.
    units_total: int | None
    units_done: int
    # The file the running step reads; None when the run is not running, has
    # not read its files yet, or is on its last step (the whole pull request).
    current_path: str | None = None
    # The changed files the model does not read, and why; empty until the run
    # has read its files.
    skipped: list[SkippedFile] = []
    # Comments dropped because their quotes were not in the code, and drafts
    # the last step discarded as repeats.
    unverified_count: int
    repeat_count: int
    created_at: datetime
    # When the run's latest step began.
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def build(cls, run: ReviewRun, head_sha: str | None) -> "RunOut":
        """``run`` as shown; ``head_sha`` is the pull request's head commit
        the answer judges ``superseded`` against (None: not known)."""
        out = cls.model_validate(run)
        stored = RunStatus(run.status)
        out.status = run_state(stored, run.commit_sha, head_sha)
        if stored in (RunStatus.QUEUED, RunStatus.RUNNING):
            # The columns hold the steps' notes, and no verdict yet.
            out.summary = None
            out.verdict = None
        plan = Plan.of(run)
        if plan is not None:
            out.skipped = plan.skipped
            if stored is RunStatus.RUNNING:
                out.current_path = plan.current_path(run.units_done)
        return out


class ModelReviewOut(BaseModel):
    """Whether a model review can be started now."""

    available: bool
    # Why not: the words a start would be refused with (409). None when available.
    reason: str | None
    # The model a run starts with unless another is picked: the reviewer
    # role's. None while the review model is off.
    model: str | None
    # The models a run may be started with: the review endpoint's, then
    # OpenRouter's (once BEACON_OPENROUTER_PURPOSES allows beacon.review).
    models: list[str]
    # Of those, the ones on OpenRouter: the code is sent to a third party.
    remote_models: list[str]


class ModelRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # One of ``ModelReviewOut.models``; left out: the reviewer role's model.
    model: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class MergeOut(BaseModel):
    """Whether the pull request can be merged from Beacon now."""

    available: bool
    # Why not: the words a merge would be refused with (409). None when available.
    reason: str | None


class ReviewPageOut(BaseModel):
    task_id: str
    repo: str | None
    base_branch: str | None
    work_branch: str | None
    pr: PullOut
    files: list[FileOut]
    # True when the pull request may have more files than Beacon reads.
    files_cut: bool
    # Drafts and submitted comments, oldest first; discarded ones are left out.
    comments: list[CommentOut]
    # Newest first, the last 20.
    reviews: list[ReviewOut]
    runs: list[RunOut]
    model_review: ModelReviewOut
    # Merge is offered once the newest review approves the current head.
    merge: MergeOut
    # The session a question goes to (the last one that held the task).
    consult_session_id: str | None


class ActivityOut(BaseModel):
    """What Beacon itself holds of the review, read from the database alone
    (no call to GitHub): for polling while a model run is open."""

    # Same lists as on the page; ``outdated`` is judged against the head
    # commit the task last saw.
    comments: list[CommentOut]
    reviews: list[ReviewOut]
    runs: list[RunOut]


class ConsultOut(BaseModel):
    session_id: str
    # The operator reply that carries the question (a directive id).
    message_id: str


def _comment_out(view: DraftView) -> CommentOut:
    return CommentOut.build(view.comment, view.head_sha)


@router.get("/{task_id}/review")
async def get_review(
    task_id: UrlText, db: Db, settings: SettingsDep, github: GitHubDep
) -> ReviewPageOut:
    """The pull request's files, read live from GitHub, with Beacon's drafts,
    submitted reviews and model runs. 409 when GitHub is off or the task has
    no pull request yet; 502 when GitHub fails."""
    page = await service.page(db, settings, github, task_id)
    await db.commit()
    head = page.pull.head_sha
    reason = jobs.refusal(settings, page.pull.state, page.runs)
    not_mergeable = merge.refusal(page.task.status, page.pull, merge.newest_submitted(page.reviews))
    return ReviewPageOut(
        task_id=page.task.task_id,
        repo=page.task.repo,
        base_branch=page.task.base_branch,
        work_branch=page.task.work_branch,
        pr=PullOut.build(page.pull),
        files=[FileOut.build(f) for f in page.files],
        files_cut=len(page.files) >= MAX_PR_FILES,
        comments=[CommentOut.build(c, head) for c in page.comments],
        reviews=[ReviewOut.model_validate(r) for r in page.reviews],
        runs=[RunOut.build(r, head) for r in page.runs],
        model_review=ModelReviewOut(
            available=reason is None,
            reason=reason,
            model=(
                await roles.model_for_role(db, settings, roles.REVIEWER)
                if settings.review_ai_enabled
                else None
            ),
            models=settings.review_model_list,
            remote_models=settings.review_remote_model_list,
        ),
        merge=MergeOut(available=not_mergeable is None, reason=not_mergeable),
        consult_session_id=page.consult_session_id,
    )


@router.get("/{task_id}/review/activity")
async def get_activity(task_id: UrlText, db: Db) -> ActivityOut:
    """The comments, submitted reviews and model runs of the task, from
    Beacon's database only: cheap enough to poll while a run is open (the
    page reads GitHub on every view). A comment is ``outdated`` against the
    head commit the task last saw; the page's view refreshes it. 404 for an
    unknown task."""
    found = await service.activity(db, task_id)
    head = found.task.pr_head_sha
    return ActivityOut(
        comments=[CommentOut.build(c, head) for c in found.comments],
        reviews=[ReviewOut.model_validate(r) for r in found.reviews],
        runs=[RunOut.build(r, head) for r in found.runs],
    )


@router.post("/{task_id}/review/comments", status_code=status.HTTP_201_CREATED)
async def add_draft(
    task_id: UrlText,
    body: DraftIn,
    db: Db,
    settings: SettingsDep,
    github: GitHubDep,
    actor: HumanPrincipal,
) -> CommentOut:
    """A draft on the pull request's current head commit. 422 when GitHub
    would refuse the line (not in the file's diff, or not on that side)."""
    view = await drafts.add_draft(db, actor, github, task_id, body, settings=settings)
    await db.commit()
    return _comment_out(view)


@router.patch("/{task_id}/review/comments/{comment_id}")
async def edit_draft(
    task_id: UrlText, comment_id: UrlText, body: DraftEdit, db: Db, actor: HumanPrincipal
) -> CommentOut:
    """Change a draft's text; 409 for a submitted or discarded comment."""
    view = await drafts.edit_draft(db, actor, task_id, comment_id, body.body)
    await db.commit()
    return _comment_out(view)


@router.delete("/{task_id}/review/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_draft(
    task_id: UrlText, comment_id: UrlText, db: Db, actor: HumanPrincipal
) -> None:
    """Discard a draft; 409 for a submitted or discarded comment."""
    await drafts.discard_draft(db, actor, task_id, comment_id)
    await db.commit()


@router.post("/{task_id}/review/submit")
async def submit_review(
    task_id: UrlText,
    body: SubmitIn,
    db: Db,
    settings: SettingsDep,
    github: GitHubDep,
    actor: HumanPrincipal,
) -> ReviewOut:
    """Post the drafts of the current head commit as one GitHub review.
    A refusal is stored (state failed, the drafts stay) and answered 502
    with GitHub's reason; 409 while another submit of the task is in flight."""
    review: CodeReview = await submit.submit(db, actor, github, task_id, body, settings=settings)
    await db.commit()
    if review.state == ReviewState.FAILED.value:
        raise BadGateway(review.error or "GitHub refused the review")
    return ReviewOut.model_validate(review)


@router.post("/{task_id}/review/merge", status_code=status.HTTP_204_NO_CONTENT)
async def merge_pull(
    task_id: UrlText, db: Db, settings: SettingsDep, github: GitHubDep, actor: HumanPrincipal
) -> None:
    """Merge the pull request the operator approved in Beacon; the task goes
    to done. 409 when the task is not in review, the pull request is not open,
    or the newest review does not approve its current head; 502 when GitHub
    refuses (a push since the page was read, a conflict, branch protection)."""
    await merge.merge(db, actor, github, task_id, settings=settings)
    await db.commit()


@router.post("/{task_id}/review/consult", status_code=status.HTTP_201_CREATED)
async def ask_session(
    task_id: UrlText, body: ConsultIn, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> ConsultOut:
    """Ask the session that last held the task about a file (and a line),
    or, without a path, about the whole pull request: an operator reply,
    delivered with the session's next hook. 409 when no session ever held the
    task or replies are switched off."""
    reply = await consult.consult(db, actor, task_id, body, settings=settings)
    await db.commit()
    return ConsultOut(session_id=reply.session_id, message_id=reply.directive_id)


@router.post("/{task_id}/review/model-run", status_code=status.HTTP_201_CREATED)
async def start_model_run(
    task_id: UrlText,
    db: Db,
    settings: SettingsDep,
    actor: HumanPrincipal,
    body: ModelRunIn | None = None,
) -> RunOut:
    """Queue a model review of the pull request: the review model drafts
    comments, the operator decides what to submit. 409 when the review model
    or GitHub is off, there is no pull request, or a run is already open;
    422 for a model the review endpoint does not offer."""
    model = body.model if body is not None else None
    run: ReviewRun = await jobs.start_run(db, actor, task_id, settings=settings, model=model)
    await db.commit()
    # Just queued: not done, so nothing to judge against the head.
    return RunOut.build(run, None)
