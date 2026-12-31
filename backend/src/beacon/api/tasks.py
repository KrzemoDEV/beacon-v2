"""The task board, for the panel (the human principal only).

The routes are thin: they parse the request, call the Board's services
(``beacon.board.tasks``, ``leases``, ``permissions``) with the logged-in
principal, commit, and re-read what the database now holds. The rules and
the audit rows live in the services; ``DomainError``
becomes 404/409/403/400 in the one exception handler in ``main.py``.

Every route needs the login cookie. A machine's ``bm_…`` token is refused
(401) like no credential at all: no reporter credential reaches the board.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.agents.folders import project_folder_machines
from beacon.agents.protocol import MODEL, Tool
from beacon.agents.start import start_task_session
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.api.task_specs import SpecOut, spec_out
from beacon.board import deletion, dependencies, grants, leases, permissions, task_starts
from beacon.board import tasks as board_tasks
from beacon.board.directives import SpecSent
from beacon.board.tasks import TaskPatch, TaskSpec
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain import criteria
from beacon.domain.directives import DirectiveKind
from beacon.domain.reviews import PrState
from beacon.domain.status import effective_stale_after
from beacon.domain.tasks import TaskStartOutcome, TaskStatus
from beacon.errors import Conflict, NotFound
from beacon.models import (
    AgentSession,
    Assignment,
    Directive,
    Project,
    Pull,
    Task,
    TaskStart,
    ToolGrant,
)
from beacon.retrieval import pack
from beacon.specs import store as specs_store
from beacon.specs.content import SpecStatus
from beacon.specs.tiers import Complexity
from beacon.text import one_line

router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=[CurrentUser])

# How long `result_excerpt` gets: about two lines of a board card.
EXCERPT = 200


class AssignmentOut(BaseModel):
    assignment_id: str
    task_id: str
    session_id: str
    machine: str
    claimed_at: datetime
    delivered_at: datetime | None
    released_at: datetime | None
    outcome: str | None
    # Derived, for a live lease only: when the sweep will take the task
    # back if the session stays quiet.
    lease_expires_at: datetime | None
    # True while the brief waits for a hook that can carry it (an idle
    # session gets it only at its next prompt or SessionStart).
    brief_pending: bool
    # How the delivered brief carried the task's execution spec: whole, or as
    # a pointer to the `task_spec` tool (too long for the session's hook).
    # None: no spec was ready at assign, or the brief has not been delivered
    # (still waiting, cancelled or expired).
    spec_sent: SpecSent | None


class TaskStartOut(BaseModel):
    """A session Beacon started for the task (``board/task_starts.py``)."""

    start_id: str
    action_id: str
    session_id: str
    machine: str
    tool: Tool
    created_at: datetime
    # Set when the session's first event leased it the task.
    linked_at: datetime | None
    # Set when the start failed; `outcome` and `error` say why.
    failed_at: datetime | None
    # None while the start is open.
    outcome: TaskStartOutcome | None
    error: str | None
    # False: a dialog was open in the new terminal, so the kickoff prompt was
    # not typed (answer it there, then tell the session to start). None:
    # unknown yet, or no terminal.
    prompt_sent: bool | None


class StartSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    machine: Annotated[str, Field(min_length=1, max_length=100)]
    tool: Tool = "claude"
    model: Annotated[str, Field(pattern=MODEL)] | None = None


class StartSessionOut(BaseModel):
    start_id: str
    action_id: str
    session_id: str


class WaitingForOut(BaseModel):
    task_id: str
    title: str
    status: TaskStatus


class TaskSummary(BaseModel):
    task_id: str
    title: str
    project_id: str | None
    machine: str | None
    status: TaskStatus
    priority: int
    # The tasks it waits for, oldest first, and those of them not done yet:
    # while there is one, no session can get the task.
    depends_on: list[str]
    waiting_for: list[WaitingForOut]
    attempts: int
    max_attempts: int
    permitted_tools: list[str] | None
    created_at: datetime
    updated_at: datetime
    created_by_kind: str
    created_by_id: str
    # The live lease, if a session holds the task.
    assignment: AssignmentOut | None
    # Where the work lands (board/branches.py): the repository, the branch it
    # starts from and the task's own branch. All None for a task without a
    # repository.
    repo: str | None
    base_branch: str | None
    work_branch: str | None
    # The pull request of work_branch, as the GitHub App last saw it:
    # `pull_id` is its address in Beacon (/api/pulls/{pull_id}).
    pull_id: str | None
    pr_number: int | None
    pr_url: str | None
    pr_state: PrState | None
    pr_head_sha: str | None
    # The start of `result`, on one line (the reason of a blocked task on the
    # board). Untrusted plain text, like `result`.
    result_excerpt: str | None
    # The acceptance criteria (the `- [ ]` items of `acceptance`), and how
    # many of them the owner checked.
    criteria_total: int
    criteria_owner_checked: int
    # The current execution spec's complexity (None: no spec yet), and the
    # status of the task's newest spec generation (None: never generated).
    spec_complexity: Complexity | None
    spec_status: SpecStatus | None
    # A new session being started for the task (Assign, "New session"):
    # the task is leased to it on its first event. None: no start is open.
    pending_start: TaskStartOut | None


class CriterionOut(BaseModel):
    # 1, 2, 3 ... in the order of the items in `acceptance`.
    n: int
    text: str
    # SHA-256 of `text`, hex: send it back with a check, so a check never
    # lands on a criterion whose text changed meanwhile.
    text_sha: str
    # When the session working on the task said the work meets it (this
    # attempt only), and when the owner checked it in Review.
    session_checked_at: datetime | None
    owner_checked_at: datetime | None


class CriterionCheck(BaseModel):
    checked: bool
    text_sha: str = Field(pattern=r"^[0-9a-f]{64}$")


class StatusCounts(BaseModel):
    queued: int
    assigned: int
    in_progress: int
    blocked: int
    review: int
    done: int
    failed: int
    cancelled: int


class ProjectTaskCounts(BaseModel):
    # None: the tasks of no project.
    project_id: str | None
    by_status: StatusCounts


class TaskCounts(BaseModel):
    by_status: StatusCounts
    # Only projects that have tasks, ordered by project_id, None last.
    by_project: list[ProjectTaskCounts]


class GrantOut(BaseModel):
    grant_id: str
    tool: str
    granted_at: datetime
    expires_at: datetime
    granted_by_kind: str
    reason: str


class TaskDetail(TaskSummary):
    brief: str
    acceptance: str | None
    # The session's report, or what a human wrote. Untrusted text: the panel
    # shows it as plain text, never as markup.
    result: str | None
    # The live lease's tool grants that would allow a request right now.
    grants: list[GrantOut]
    criteria: list[CriterionOut]
    # The current execution spec, else the newest generation (while the
    # first one runs, or after it failed); None: never generated.
    spec: SpecOut | None
    # A generation newer than the current spec: a Regenerate queued,
    # running or failed (the current spec stays until a new one is done).
    spec_regeneration: SpecOut | None
    # The newest session started for the task, open, linked or failed.
    last_start: TaskStartOut | None


class GrantRequest(BaseModel):
    tool: str = Field(min_length=1, max_length=200)
    # Capped by BEACON_PERMISSION_ANSWER_TTL_SECONDS; omitted means the cap.
    ttl_seconds: int | None = Field(default=None, gt=0)


class StatusChange(BaseModel):
    status: TaskStatus
    result: str | None = Field(default=None, max_length=board_tasks.MAX_RESULT)


class AssignRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=200)


async def assignment_outs(
    db: AsyncSession, rows: Sequence[Assignment], default_stale_after: timedelta
) -> list[AssignmentOut]:
    """``rows`` as the API shows them, with the derived fields. Two queries
    for any number of rows: the sessions' last event with their project's
    staleness threshold, and each lease's brief (how it carried the spec,
    and for a live lease whether it still waits to be delivered)."""
    live = [row for row in rows if row.released_at is None]
    # session_id -> (last event received, the lease's staleness threshold)
    seen: dict[str, tuple[datetime, timedelta, datetime | None]] = {}
    if live:
        # LEFT JOIN (outerjoin): a session without a project still counts,
        # with NULL for the threshold, which means the server default.
        seen_rows = await db.execute(
            select(
                AgentSession.session_id,
                AgentSession.last_event_received_at,
                Project.stale_after_seconds,
                AgentSession.tool_call_since,
            )
            .outerjoin(Project, Project.project_id == AgentSession.project_id)
            .where(AgentSession.session_id.in_([row.session_id for row in live]))
        )
        seen = {
            session_id: (at, effective_stale_after(seconds, default_stale_after), tool_since)
            for session_id, at, seconds, tool_since in seen_rows
        }
    briefs = await _briefs(db, [row.assignment_id for row in rows])
    out = []
    for row in rows:
        session = seen.get(row.session_id)
        expires = None
        if row.released_at is None and session is not None:
            last, stale_after, tool_since = session
            expires = leases.lease_expires_at(row.claimed_at, last, stale_after, tool_since)
        brief = briefs.get(row.assignment_id)
        out.append(
            AssignmentOut(
                assignment_id=row.assignment_id,
                task_id=row.task_id,
                session_id=row.session_id,
                machine=row.machine,
                claimed_at=row.claimed_at,
                delivered_at=row.delivered_at,
                released_at=row.released_at,
                outcome=row.outcome,
                lease_expires_at=expires,
                brief_pending=row.released_at is None and brief is not None and brief[1],
                spec_sent=None if brief is None else brief[0],
            )
        )
    return out


async def _briefs(
    db: AsyncSession, assignment_ids: list[str]
) -> dict[str, tuple[str | None, bool]]:
    """Each assignment's brief: its ``spec_sent`` once it was delivered
    (None before), and whether it still waits for a hook (not delivered,
    not cancelled, not expired)."""
    if not assignment_ids:
        return {}
    waiting = and_(
        Directive.delivered_at.is_(None),
        Directive.cancelled_at.is_(None),
        Directive.expires_at > utcnow(),
    )
    rows = await db.execute(
        select(
            Directive.assignment_id,
            Directive.payload["spec_sent"].astext,
            Directive.delivered_at.is_not(None),
            waiting,
        ).where(
            Directive.assignment_id.in_(assignment_ids),
            Directive.kind == DirectiveKind.ASSIGN_TASK,
        )
    )
    return {
        assignment_id: (spec_sent if delivered else None, bool(pending))
        for assignment_id, spec_sent, delivered, pending in rows
        if assignment_id is not None
    }


def _criteria(task: Task) -> list[CriterionOut]:
    """The task's criteria with their ticks (domain/criteria.py)."""
    found = criteria.parse(task.acceptance)
    ticks = criteria.by_n(task.acceptance_checks, found)
    out = []
    for criterion in found:
        tick = ticks.get(criterion.n, {})
        out.append(
            CriterionOut(
                n=criterion.n,
                text=criterion.text,
                text_sha=criterion.text_sha,
                session_checked_at=criteria.parse_time(tick.get("session_at")),
                owner_checked_at=criteria.parse_time(tick.get("owner_at")),
            )
        )
    return out


def _excerpt(result: str | None) -> str | None:
    """The start of ``result`` on one line, at most ``EXCERPT`` characters."""
    if result is None:
        return None
    flat = one_line(result)
    if len(flat) <= EXCERPT:
        return flat or None
    return flat[: EXCERPT - 1].rstrip() + "…"


def _summary_fields(
    task: Task,
    assignment: AssignmentOut | None,
    found: list[CriterionOut],
    mark: specs_store.BoardMark | None,
    pending_start: TaskStart | None,
    pull: Pull | None,
    waits_for: list[dependencies.Dependency],
) -> dict[str, object]:
    return {
        "task_id": task.task_id,
        "title": task.title,
        "project_id": task.project_id,
        "machine": task.machine,
        "status": task.status,
        "priority": task.priority,
        "depends_on": [d.task_id for d in waits_for],
        "waiting_for": [
            WaitingForOut(task_id=d.task_id, title=d.title, status=d.status)
            for d in waits_for
            if d.status is not TaskStatus.DONE
        ],
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "permitted_tools": task.permitted_tools,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "created_by_kind": task.created_by_kind,
        "created_by_id": task.created_by_id,
        "assignment": assignment,
        "repo": task.repo,
        "base_branch": task.base_branch,
        "work_branch": task.work_branch,
        "pull_id": task.pull_id,
        "pr_number": None if pull is None else pull.number,
        "pr_url": None if pull is None else pull.url,
        "pr_state": None if pull is None else pull.state,
        "pr_head_sha": None if pull is None else pull.head_sha,
        "result_excerpt": _excerpt(task.result),
        "criteria_total": len(found),
        "criteria_owner_checked": sum(1 for c in found if c.owner_checked_at is not None),
        "spec_complexity": None if mark is None else mark.complexity,
        "spec_status": None if mark is None else mark.status,
        "pending_start": None if pending_start is None else _start_out(pending_start),
    }


def _start_out(row: TaskStart) -> TaskStartOut:
    return TaskStartOut.model_validate(row, from_attributes=True)


async def task_detail(db: AsyncSession, task_id: str, settings: Settings) -> TaskDetail:
    # populate_existing: what the database holds now, not a copy cached
    # earlier in this request.
    task = await db.get(Task, task_id, populate_existing=True)
    if task is None:
        raise NotFound(f"no task {task_id!r}")
    live = await leases.live_assignment(db, task_id)
    assignment = None
    active: list[GrantOut] = []
    if live is not None:
        [assignment] = await assignment_outs(db, [live], settings.stale_after)
        active = [_grant_out(g) for g in await grants.active(db, live.assignment_id)]
    found = _criteria(task)
    specs = await specs_store.for_task(db, task_id)
    last_start = await task_starts.latest_start(db, task_id)
    pending = last_start if last_start is not None and last_start.outcome is None else None
    pull = await db.get(Pull, task.pull_id, populate_existing=True) if task.pull_id else None
    waits_for = (await dependencies.of_tasks(db, [task_id])).get(task_id, [])
    return TaskDetail(
        **_summary_fields(task, assignment, found, _mark(specs), pending, pull, waits_for),
        last_start=None if last_start is None else _start_out(last_start),
        brief=task.brief,
        acceptance=task.acceptance,
        result=task.result,
        grants=active,
        criteria=found,
        spec=None if specs.shown is None else spec_out(specs.shown, task, settings),
        spec_regeneration=(
            None if specs.regeneration is None else spec_out(specs.regeneration, task, settings)
        ),
    )


def _mark(specs: specs_store.TaskSpecs) -> specs_store.BoardMark | None:
    """The board mark of the detail page's specs (as ``board_marks`` gives it)."""
    if specs.shown is None:
        return None
    newest = specs.regeneration or specs.shown
    complexity = specs.shown.complexity if specs.shown.is_current else None
    return specs_store.BoardMark(complexity=complexity, status=newest.status)


def _grant_out(row: ToolGrant) -> GrantOut:
    return GrantOut(
        grant_id=row.grant_id,
        tool=row.tool,
        granted_at=row.granted_at,
        expires_at=row.expires_at,
        granted_by_kind=row.granted_by_kind,
        reason=row.reason,
    )


@router.get("", response_model=list[TaskSummary])
async def list_tasks(
    db: Db,
    settings: SettingsDep,
    status: Annotated[TaskStatus | None, Query()] = None,
    project_id: Annotated[UrlText | None, Query(max_length=200)] = None,
    machine: Annotated[UrlText | None, Query(max_length=200)] = None,
    session_id: Annotated[UrlText | None, Query(max_length=200)] = None,
    created_from: AwareDatetime | None = None,
    created_to: AwareDatetime | None = None,
) -> list[TaskSummary]:
    """The board's order: live work before finished work, each newest
    created first, then most urgent first. ``created_from`` (inclusive) and
    ``created_to`` (exclusive) keep the tasks created in that window. Seven
    queries in total, however many tasks there are (never one per task)."""
    tasks, live = await board_tasks.list_tasks(
        db,
        status=status,
        project_id=project_id,
        machine=machine,
        session_id=session_id,
        created_from=created_from,
        created_to=created_to,
        newest_first=True,
    )
    outs = {
        a.task_id: a for a in await assignment_outs(db, list(live.values()), settings.stale_after)
    }
    marks = await specs_store.board_marks(db, [task.task_id for task in tasks])
    starts = await task_starts.open_starts(db, [task.task_id for task in tasks])
    waits_for = await dependencies.of_tasks(db, [task.task_id for task in tasks])
    pull_ids = [task.pull_id for task in tasks if task.pull_id is not None]
    pulls = {p.pull_id: p for p in await db.scalars(select(Pull).where(Pull.pull_id.in_(pull_ids)))}
    return [
        TaskSummary(
            **_summary_fields(
                task,
                outs.get(task.task_id),
                _criteria(task),
                marks.get(task.task_id),
                starts.get(task.task_id),
                pulls.get(task.pull_id) if task.pull_id is not None else None,
                waits_for.get(task.task_id, []),
            )
        )
        for task in tasks
    ]


@router.get("/counts", response_model=TaskCounts)
async def task_counts(
    db: Db,
    created_from: AwareDatetime | None = None,
    created_to: AwareDatetime | None = None,
) -> TaskCounts:
    """True totals per status, overall and per project, over every task
    ever (finished ones too; the list above is capped), or those created in
    the same window as the list. One query."""
    zero = {s.value: 0 for s in TaskStatus}
    overall = dict(zero)
    per_project: dict[str | None, dict[str, int]] = {}
    for project_id, task_status, count in await board_tasks.count_tasks(
        db, created_from=created_from, created_to=created_to
    ):
        overall[task_status.value] += count
        per_project.setdefault(project_id, dict(zero))[task_status.value] += count
    # None (no project) sorts last.
    order = sorted(per_project, key=lambda p: (p is None, p or ""))
    return TaskCounts(
        by_status=StatusCounts(**overall),
        by_project=[
            ProjectTaskCounts(project_id=p, by_status=StatusCounts(**per_project[p])) for p in order
        ],
    )


@router.post("", response_model=TaskDetail, status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskSpec, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> TaskDetail:
    task = await board_tasks.create_task(db, actor, body)
    await db.commit()
    return await task_detail(db, task.task_id, settings)


@router.get("/{task_id}", response_model=TaskDetail)
async def get_task(task_id: UrlText, db: Db, settings: SettingsDep) -> TaskDetail:
    return await task_detail(db, task_id, settings)


@router.patch("/{task_id}", response_model=TaskDetail)
async def update_task(
    task_id: UrlText, body: TaskPatch, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> TaskDetail:
    await board_tasks.update_task(db, actor, task_id, body)
    await db.commit()
    return await task_detail(db, task_id, settings)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(task_id: UrlText, db: Db, actor: HumanPrincipal) -> None:
    """Delete the task with its attempts, grants and specs (the audit log
    keeps its history, and its pull request keeps its reviews). 409 while a
    session holds it (``task_held``) or another task depends on it
    (``task_has_dependents``)."""
    await deletion.delete_task(db, actor, task_id)
    await db.commit()


@router.put("/{task_id}/criteria/{n}", response_model=TaskDetail)
async def check_criterion(
    task_id: UrlText,
    n: int,
    body: CriterionCheck,
    db: Db,
    settings: SettingsDep,
    actor: HumanPrincipal,
) -> TaskDetail:
    """Check (or uncheck) acceptance criterion ``n`` as the owner. 409 with
    code ``criteria_changed`` when its text no longer hashes to ``text_sha``."""
    await leases.check_criterion(db, actor, task_id, n, body.checked, body.text_sha)
    await db.commit()
    return await task_detail(db, task_id, settings)


@router.post("/{task_id}/status", response_model=TaskDetail)
async def set_status(
    task_id: UrlText, body: StatusChange, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> TaskDetail:
    await leases.set_task_status(db, actor, task_id, body.status, body.result, settings=settings)
    await db.commit()
    return await task_detail(db, task_id, settings)


@router.post("/{task_id}/assign", response_model=TaskDetail)
async def assign_task(
    task_id: UrlText, body: AssignRequest, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> TaskDetail:
    knowledge = await pack.for_task(db, settings, task_id, body.session_id)
    await leases.assign_task(
        db, actor, task_id, body.session_id, settings=settings, knowledge=knowledge
    )
    await db.commit()
    return await task_detail(db, task_id, settings)


@router.get("/{task_id}/start-machines", response_model=list[str])
async def start_machines(task_id: UrlText, db: Db) -> list[str]:
    """The machines where a session could be started for the task: those
    where its project has a known folder (and only its pinned machine, if
    it has one). Whether each one's agent is connected and able is on the
    machine list; this says only where Beacon knows the folder."""
    task = await db.get(Task, task_id)
    if task is None:
        raise NotFound(f"no task {task_id!r}")
    if task.project_id is None:
        return []
    names = await project_folder_machines(db, task.project_id)
    return [name for name in names if task.machine is None or name == task.machine]


@router.post(
    "/{task_id}/start-session",
    response_model=StartSessionOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_task_session_route(
    task_id: UrlText,
    body: StartSessionRequest,
    db: Db,
    settings: SettingsDep,
    actor: HumanPrincipal,
) -> StartSessionOut:
    """Start a new session for a queued task on a machine, and lease the task
    to it as soon as it reports.

    Queued, not done (202): the task shows the start as ``pending_start``
    until the session's first event leases it the task (the brief goes on
    that event's answer), or the start fails (``last_start``). 409 when the
    task cannot be assigned now, has no project, is pinned elsewhere, is
    being started already, or the machine's agent is off, too old or knows
    no folder of the project.
    """
    # Before any lock: the embedder is never waited on inside a transaction.
    session_id = str(uuid.uuid4())
    knowledge = await pack.for_task(db, settings, task_id, session_id)
    start = await start_task_session(
        db,
        settings,
        actor=actor,
        task_id=task_id,
        machine_name=body.machine,
        tool=body.tool,
        model=body.model,
        knowledge=knowledge,
        session_id=session_id,
    )
    await db.commit()
    return StartSessionOut(
        start_id=start.start_id, action_id=start.action_id, session_id=start.session_id
    )


@router.post("/{task_id}/release", response_model=TaskDetail)
async def release_task(
    task_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> TaskDetail:
    await leases.release_task(db, actor, task_id, settings=settings)
    await db.commit()
    return await task_detail(db, task_id, settings)


@router.get("/{task_id}/assignments", response_model=list[AssignmentOut])
async def list_assignments(task_id: UrlText, db: Db, settings: SettingsDep) -> list[AssignmentOut]:
    """Every attempt, newest first: which session tried, and how it ended."""
    if await db.get(Task, task_id) is None:
        raise NotFound(f"no task {task_id!r}")
    rows = (
        await db.scalars(
            select(Assignment)
            .where(Assignment.task_id == task_id)
            .order_by(Assignment.claimed_at.desc())
        )
    ).all()
    return await assignment_outs(db, rows, settings.stale_after)


@router.post("/{task_id}/grants", response_model=GrantOut, status_code=status.HTTP_201_CREATED)
async def grant_tool(
    task_id: UrlText, body: GrantRequest, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> GrantOut:
    """``answer_permission``: let the session holding this task use one of
    its permitted tools without asking, for a short time. It affects the
    session's next requests, not a prompt already on its screen."""
    lease = await leases.live_assignment(db, task_id)
    if lease is None:
        if await db.get(Task, task_id) is None:
            raise NotFound(f"no task {task_id!r}")
        raise Conflict("no session holds this task")
    grant = await permissions.answer_permission(
        db,
        actor,
        lease.session_id,
        body.tool,
        body.ttl_seconds,
        task_id=task_id,
        settings=settings,
    )
    await db.commit()
    return _grant_out(grant)


@router.delete("/{task_id}/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_grant(task_id: UrlText, grant_id: UrlText, db: Db, actor: HumanPrincipal) -> None:
    """End a grant now. Idempotent."""
    await permissions.revoke_grant(db, actor, task_id, grant_id)
    await db.commit()
