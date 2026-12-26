"""Model reviews: the review model reads a pull request one changed
file at a time and drafts comments (docs/github.md#the-review-model).

``start_run`` queues a ``ReviewRun`` and its first ``review_model_run`` job.
The worker runs one job at a time, so a run is a chain of short jobs, one
per step, each queueing the next:

* **Step 0** claims the run, reads the pull request's head and files from
  GitHub, and pins what it read: the head in ``commit_sha``, the number of
  steps in ``units_total`` (one per changed file that can be reviewed, plus
  one) and the plan in ``plan`` (those files in order, and the files left
  out with the reason). Then it goes on as any step *k*.
* **Step k** (one per file) reviews the k-th file of the stored plan (never
  a list derived again: the guidelines, which decide what fits, may have
  been edited since) with the code around it
  (``review_model.context``, read from a snapshot of the repository at the
  pinned head) and stores the comments that survived as drafts of the
  ``reviewer_model`` author at once. The file's summary waits for the last
  step as JSON in ``ReviewRun.summary`` (``run_rows.Progress``; the API does not
  show it while the run is open). ``units_done`` counts the steps done. A file
  whose answer is not the JSON asked for is noted as not reviewed and the run
  goes on; it fails only when no file's answer could be read.
* **The last step** consolidates (``review_model.review.consolidate``):
  discards the drafts it names as duplicates, adds comments across files,
  writes the final summary and marks the run ``done``.

Every step reads the head again: a pull request that changed during the
review fails the run (``HEAD_MOVED``), because its drafts would anchor to
code that is gone. A repository that cannot be downloaded is not a failure:
its files are reviewed from their diff alone, and the summary says so.
Drafts already stored stay when a later step fails; a run that finishes
discards the earlier runs' drafts the operator never touched, so running the
review again does not pile up repeats. Nothing is submitted: the operator
decides what reaches GitHub.

One run per pull request at a time; each job runs once (no retry: a failed review
says so, and the operator starts another). A run the worker lost (killed,
timed out) stays open until ``STALE_AFTER`` has passed since its last
progress, then the next ``start_run`` marks it ``failed``. The last progress
is ``started_at``: each step stamps it when it begins. A late finisher
cannot undo that: a step writes only while its run is still ``running``.

Like ``github.sync``, no transaction is open while GitHub or the model
answers: each step commits what it read before the calls, then writes its
result in a new transaction.

A run on an OpenRouter model is one trace in Phoenix (``llm.export``): every
step's calls join it, and the step that ends the run sends its outcome.
"""

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Final

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.ai import roles
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import PrState, RunStatus
from beacon.errors import Conflict, NotFound, Unprocessable
from beacon.github import pulls
from beacon.github.client import GitHubClient, GitHubError, PrFile
from beacon.github.client import shared as shared_github
from beacon.github.snapshot import RepoSnapshot, snapshot
from beacon.ids import new_id
from beacon.llm.export import Ending, Trace, tracing
from beacon.models import Project, Pull, ReviewRun
from beacon.review_model.answer import MALFORMED, MalformedReview
from beacon.review_model.client import ReviewModelClient, ReviewModelError
from beacon.review_model.client import shared as shared_model
from beacon.review_model.context import build_unit, build_units
from beacon.review_model.review import (
    TokenBudget,
    UnitReview,
    consolidate,
    review_unit,
    unit_room,
)
from beacon.reviews import run_rows
from beacon.reviews.service import GITHUB_OFF, PULL_MERGED, check_human, check_known, find_pull
from beacon.worker.jobs import enqueue
from beacon.worker.registry import JobContext, handler

log = logging.getLogger(__name__)

RUN_JOB: Final = "review_model_run"
# The model's own request may take 900 s (review_model/client.py), the
# repository's download 120 s (github/client.py); the rest is GitHub's other
# calls, the search for the code around a file and the writes.
RUN_TIMEOUT_SECONDS: Final = 1200
# A run without progress for this long was lost by the worker.
STALE_AFTER: Final = timedelta(hours=1)

MODEL_OFF: Final = (
    "the review model is off (BEACON_REVIEW_AI_BASE_URL is not set, and "
    "BEACON_OPENROUTER_PURPOSES does not allow beacon.review)"
)
RUN_OPEN: Final = "a model review of this pull request is already queued or running"
HEAD_MOVED: Final = "the pull request changed during the review; run it again"
GUIDELINES_CHANGED: Final = (
    "the review guidelines changed during the review and a file no longer fits; run it again"
)
NO_PLAN: Final = "the run began before its plan was stored; run it again"
_OPEN: Final = (RunStatus.QUEUED.value, RunStatus.RUNNING.value)


class _RunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=200)
    # A job queued before runs were chains has no step: it is the first.
    step: int = Field(default=0, ge=0)


@dataclass(frozen=True, slots=True)
class _Target:
    """What a step needs of its run, read before the GitHub and model calls."""

    run_id: str
    repo: str
    number: int
    guidelines: str
    # The head the run reads; step 0 pins it.
    commit_sha: str
    # The model start_run chose; every step asks this one.
    model: str
    # The run's plan: stored by step 0, so None only before it (and for a
    # run queued before plans were stored).
    plan: run_rows.Plan | None


@dataclass(frozen=True, slots=True)
class _Pull:
    """The pull request as one step reads it: its files (the same on every
    step: same head), the run's plan, and the room for one file's material."""

    files: list[PrFile]
    plan: run_rows.Plan
    room: int


# --- queueing -----------------------------------------------------------------------------


async def start_run(
    db: AsyncSession,
    actor: Principal,
    pull_id: str,
    *,
    settings: Settings,
    model: str | None = None,
) -> ReviewRun:
    """Queue a model review of the pull request (the caller commits),
    by ``model``, else by the reviewer role's model.

    Raises:
        Conflict: the review model or GitHub is off, the pull request is
            merged or in a repository Beacon does not know, or a run of it is
            already queued or running.
        NotFound: no such pull request.
        Unprocessable: ``model`` is not one of the review endpoint's models.
    """
    check_human(actor)
    if not settings.review_ai_enabled:
        raise Conflict(MODEL_OFF, code="review_model_off")
    if not settings.github_enabled:
        raise Conflict(GITHUB_OFF, code="github_off")
    offered = settings.review_model_list
    if model is not None and model not in offered:
        raise Unprocessable(
            f"{model!r} is not one of the review models ({', '.join(offered)})",
            code="unknown_model",
        )
    if model is None:
        model = await roles.model_for_role(db, settings, roles.REVIEWER)
    # The row's lock makes "is one open? then add one" a single step.
    pull = await db.get(Pull, pull_id, with_for_update=True, populate_existing=True)
    if pull is None:
        raise NotFound(f"no pull request {pull_id!r}")
    check_known(pull)
    # The state Beacon last saw (the page and the sync keep it current).
    if pull.state == PrState.MERGED.value:
        raise Conflict(PULL_MERGED, code="pull_request_merged")
    await _fail_stale_runs(db, pull_id)
    if await db.scalar(select(exists().where(ReviewRun.pull_id == pull_id, _is_open()))):
        raise Conflict(RUN_OPEN, code="run_open")
    run = ReviewRun(
        run_id=new_id(),
        pull_id=pull_id,
        # The job reads the head again and anchors the drafts to what it read.
        commit_sha=pull.head_sha,
        model=model or "",
        status=RunStatus.QUEUED.value,
        comment_count=0,
        units_done=0,
        unverified_count=0,
        repeat_count=0,
        created_at=utcnow(),
    )
    db.add(run)
    await db.flush()
    await _enqueue_step(db, run.run_id, 0)
    audit.record(
        db,
        actor,
        "review.model_run",
        target=run.run_id,
        payload={"pull_id": pull_id},
        detail=audit.detail(pull=pull_id, pr=pull.number, model=run.model),
    )
    await pulls.announce(db, [pull_id])
    return run


def _is_open() -> ColumnElement[bool]:
    return ReviewRun.status.in_(_OPEN)


def refusal(settings: Settings, pull_state: PrState, runs: Iterable[ReviewRun]) -> str | None:
    """Why a model review cannot be started on this pull request now, in the
    words ``start_run`` refuses with; None when it can. For the review page,
    so the panel knows before the click (GitHub and the pull request are known
    to be there: the page would not exist without them)."""
    if not settings.review_ai_enabled:
        return MODEL_OFF
    if pull_state is PrState.MERGED:
        return PULL_MERGED
    now = utcnow()
    for run in runs:
        # A run without progress for STALE_AFTER is given up by the next start.
        last_progress = run.started_at or run.created_at
        if run.status in _OPEN and last_progress >= now - STALE_AFTER:
            return RUN_OPEN
    return None


async def _fail_stale_runs(db: AsyncSession, pull_id: str) -> None:
    """Fail the open runs that made no progress for ``STALE_AFTER``:
    their worker is gone (the caller commits)."""
    now = utcnow()
    last_progress = func.coalesce(ReviewRun.started_at, ReviewRun.created_at)
    await db.execute(
        update(ReviewRun)
        .where(ReviewRun.pull_id == pull_id, _is_open(), last_progress < now - STALE_AFTER)
        .values(
            status=RunStatus.FAILED.value,
            error="the run did not finish; start another",
            finished_at=now,
        )
    )


async def _enqueue_step(db: AsyncSession, run_id: str, step: int) -> None:
    await enqueue(
        db,
        RUN_JOB,
        {"run_id": run_id, "step": step},
        # A step is queued once, whatever happens to the one before it.
        dedupe_key=f"{RUN_JOB}:{run_id}:{step}",
        max_attempts=1,
    )


# --- the job ------------------------------------------------------------------------------


@handler(RUN_JOB, timeout=RUN_TIMEOUT_SECONDS)
async def review_model_run(ctx: JobContext) -> None:
    db, settings = ctx.db, ctx.settings
    job = _RunPayload.model_validate(ctx.payload)
    target = await _begin(db, job.run_id, job.step)
    if target is None:
        return
    trace = Trace.of(
        f"review-run:{target.run_id}",
        name=f"review {target.repo}#{target.number}",
        session=f"{target.repo}#{target.number}",
        metadata={
            "repo": target.repo,
            "pr": target.number,
            "run_id": target.run_id,
        },
    )
    try:
        with tracing(trace):
            await _step(db, settings, target, job.step)
    except (GitHubError, ReviewModelError) as exc:
        await run_rows.fail(db, target.run_id, str(exc))
    await _end_trace(db, settings, trace, target.run_id)


async def _end_trace(db: AsyncSession, settings: Settings, trace: Trace, run_id: str) -> None:
    """Send the run's outcome to its trace, once the run has one."""
    run = await db.get(ReviewRun, run_id)
    if run is None or run.status in _OPEN:
        return
    ending = Ending(
        started_at=run.created_at,
        ended_at=run.finished_at or utcnow(),
        output=run.summary or "",
        error=run.error,
        metadata={
            "commit": run.commit_sha,
            "model": run.model,
            "verdict": run.verdict,
            "comments": run.comment_count,
            "unverified": run.unverified_count,
            "repeats": run.repeat_count,
            "steps_done": run.units_done,
            "steps_total": run.units_total,
        },
    )
    shared_model(settings).using(run.model or None).end_trace(trace, ending)


async def _begin(db: AsyncSession, run_id: str, step: int) -> _Target | None:
    """Mark the run ``running`` at ``step`` and commit; None when it is not
    waiting for that step (failed meanwhile, or the step was done)."""
    run = await run_rows.locked(db, run_id)
    waiting_for = RunStatus.QUEUED if step == 0 else RunStatus.RUNNING
    if run is None or run.status != waiting_for.value or run.units_done != step:
        return None
    pull = await find_pull(db, run.pull_id)
    project = None if pull.project_id is None else await db.get(Project, pull.project_id)
    target = _Target(
        run_id=run.run_id,
        repo=pull.repo,
        number=pull.number,
        guidelines=(project.review_guidelines if project else None) or "",
        commit_sha=run.commit_sha,
        model=run.model,
        plan=run_rows.Plan.of(run),
    )
    run.status = RunStatus.RUNNING.value
    # The stale sweep measures from here.
    run.started_at = utcnow()
    await pulls.announce(db, [run.pull_id])
    # Committed now: the panel shows the progress, and nothing stays open
    # while GitHub and the model answer.
    await db.commit()
    return target


async def _step(db: AsyncSession, settings: Settings, target: _Target, step: int) -> None:
    github = shared_github(settings)
    pull = await github.get_pull(target.repo, target.number)
    # start_run saw the stored state, which the poll may not have updated yet.
    if step == 0 and pull.state is PrState.MERGED:
        await run_rows.fail(db, target.run_id, PULL_MERGED)
        return
    if step > 0 and pull.head_sha != target.commit_sha:
        await run_rows.fail(db, target.run_id, HEAD_MOVED)
        return
    tokens = TokenBudget.of(settings)
    files = await github.pull_files(target.repo, target.number)
    room = unit_room(tokens, target.guidelines)
    if step == 0:
        # Without the repository: which files can be reviewed does not depend
        # on it, and the list costs next to nothing.
        planned, skipped = build_units(files, None, room)
        plan = run_rows.Plan.build([unit.path for unit in planned], skipped)
        pinned = await _pin(db, target, pull.head_sha, plan)
        if pinned is None:
            return
        target = pinned
    elif target.plan is None:
        await run_rows.fail(db, target.run_id, NO_PLAN)
        return
    else:
        plan = target.plan
    read = _Pull(files, plan, room)
    model = shared_model(settings).using(target.model or None)
    if step < len(plan.planned):
        try:
            reviewed = await _review_file(github, model, target, read, step, tokens)
        except MalformedReview as exc:
            path = plan.planned[step]
            log.warning("review run %s: %s: %s", target.run_id, path, exc)
            unread = UnitReview(path, run_rows.UNREADABLE_NOTE, [], 0)
            await _store_file(db, target, step, unread, context_missing=False, unreadable=True)
            return
        if reviewed is None:
            await run_rows.fail(db, target.run_id, GUIDELINES_CHANGED)
            return
        await _store_file(db, target, step, reviewed[0], context_missing=reviewed[1])
    else:
        await _finish(db, github, model, target, read, tokens)


async def _pin(
    db: AsyncSession, target: _Target, head_sha: str, plan: run_rows.Plan
) -> _Target | None:
    """Pin the head the run reads, its steps and its plan, and commit."""
    run = await run_rows.running(db, target.run_id)
    if run is None:
        return None
    run.commit_sha = head_sha
    # One step per file, plus the one over the whole pull request.
    run.units_total = len(plan.planned) + 1
    # Stored once: the files the steps read, in order, and those left out.
    run.plan = plan.model_dump()
    await pulls.announce(db, [run.pull_id])
    await db.commit()
    return replace(target, commit_sha=head_sha, plan=plan)


async def _review_file(
    github: GitHubClient,
    model: ReviewModelClient,
    target: _Target,
    read: _Pull,
    step: int,
    tokens: TokenBudget,
) -> tuple[UnitReview, bool] | None:
    """The review of the step's file (the plan's), and whether it lacked the
    repository. None when the file no longer fits the room: the guidelines
    grew since the plan was made."""
    path = read.plan.planned[step]
    file = next(file for file in read.files if file.path == path)
    repository = await _repository(github, target)
    # CPU-bound with a repository (a search of the whole repository): off the
    # event loop, so the worker keeps renewing the job's lease meanwhile.
    unit = await asyncio.to_thread(build_unit, file, read.files, repository, read.room)
    if unit is None:
        return None
    reviewed = await review_unit(model, guidelines=target.guidelines, unit=unit, tokens=tokens)
    return reviewed, repository is None


async def _repository(github: GitHubClient, target: _Target) -> RepoSnapshot | None:
    """The repository at the pinned head; None when GitHub would not give it
    (the review goes on with the diffs alone)."""
    try:
        return await snapshot(github, target.repo, target.commit_sha)
    except GitHubError as exc:
        log.warning("review run %s: the repository could not be read: %s", target.run_id, exc)
        return None


async def _store_file(
    db: AsyncSession,
    target: _Target,
    step: int,
    reviewed: UnitReview,
    *,
    context_missing: bool,
    unreadable: bool = False,
) -> None:
    """Store one file's drafts and summary, count the step, queue the next."""
    run = await run_rows.running(db, target.run_id)
    if run is None:
        return
    run_rows.record_file(db, run, reviewed, context_missing=context_missing, unreadable=unreadable)
    # In the same transaction as the step it follows: never lost, never twice.
    await _enqueue_step(db, run.run_id, step + 1)
    await pulls.announce(db, [run.pull_id])
    await db.commit()


async def _finish(
    db: AsyncSession,
    github: GitHubClient,
    model: ReviewModelClient,
    target: _Target,
    read: _Pull,
    tokens: TokenBudget,
) -> None:
    """The last step: the consolidation over the whole pull request."""
    drafted = await run_rows.drafted(db, target.run_id)
    notes = drafted.progress.files
    if notes and all(note.unreadable for note in notes):
        await run_rows.fail(db, target.run_id, MALFORMED)
        return
    repository = await _repository(github, target)
    # Every file with the code around it: what a comment across files may quote.
    units, _ = await asyncio.to_thread(build_units, read.files, repository, read.room)
    final = await consolidate(
        model,
        guidelines=target.guidelines,
        files=read.files,
        units=units,
        reviews=drafted.reviews,
        tokens=tokens,
    )
    await run_rows.complete(db, target.run_id, final, drafted, read.plan.skipped)
