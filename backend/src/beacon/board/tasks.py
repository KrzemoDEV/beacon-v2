"""The Board's tasks: their fields, and creating, filing, editing, locking and
listing them.

The REST routes, the MCP tools (``task_claim``, ``task_report``,
``task_create``), the lease sweep and confirmed chat actions all call the
Board's services (this module, ``leases.py``, ``permissions.py``), so each
rule lives in exactly one place. Like ``beacon.projects``, every function:

* takes the acting ``Principal`` and refuses actors that may not do this;
* raises a ``DomainError`` (``NotFound``, ``Conflict``, ``Forbidden``,
  ``Invalid``) instead of an HTTP error, so a caller without HTTP can use it;
* writes one audit row and a ``task`` notification for the panel;
* never commits: the caller owns the transaction, so the change, its audit
  row and the notification commit together or not at all.

**Locking order.** Every writer locks the task row first (``FOR UPDATE``,
``lock_task``), then touches its assignment, grants and directives. One
order everywhere means two writers on the same task queue up instead of
deadlocking. An edit of what a task waits for takes the lock of the whole
dependency graph before the row (``dependencies.py``). The lease sweep never
waits at all (``SKIP LOCKED``).
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, case, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, machines, projects
from beacon.auth.principals import Principal
from beacon.board import branches, dependencies, grants
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.db import violated_constraint
from beacon.domain import criteria
from beacon.domain.remotes import MAX_LENGTH as MAX_REMOTE
from beacon.domain.tasks import TERMINAL_TASK_STATUSES, TaskStatus
from beacon.errors import Conflict, Forbidden, Invalid, NotFound, TooManyRequests
from beacon.ids import new_id
from beacon.models import AgentSession, Assignment, Project, Task
from beacon.realtime.bus import notify
from beacon.specs import store as specs_store
from beacon.text import one_line

MAX_TITLE = 200
# A framed brief must fit Claude Code's 10,000-character context budget.
MAX_BRIEF = 6000
MAX_ACCEPTANCE = 2000
MAX_RESULT = 8000
# A session's brief leaves room for the note Beacon appends to it
# (_filed_note): under 300 characters with the longest session id.
MAX_FILED_BRIEF = MAX_BRIEF - 500

# Who may change the board. Machines and sessions may not: a session's only
# writes are reporting on its own task (report_result) and filing a new one
# for the operator to judge (file_task), each with its own narrow rules. The
# KB link (``kb``) may not either: it writes pages, never tasks.
BOARD_ACTORS = frozenset({"human", "orchestrator", "policy", "system"})


def _title_not_blank(value: str) -> str:
    # A title is shown on one line and goes into the session's context.
    value = one_line(value)
    if not value:
        raise ValueError("title must not be blank")
    return value


def _brief_not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("brief must not be blank")
    return value


def _no_nul(value: str) -> str:
    # Postgres cannot store it, so an id that holds one would fail as a 500.
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    return value


def _each_once(value: list[str]) -> list[str]:
    # dict keys are unique and keep their order.
    return list(dict.fromkeys(value))


# Annotated[type, ...] attaches validation to a type, so TaskSpec and
# TaskPatch share the same rules by sharing the type.
Title = Annotated[str, Field(min_length=1, max_length=MAX_TITLE), AfterValidator(_title_not_blank)]
Brief = Annotated[str, Field(min_length=1, max_length=MAX_BRIEF), AfterValidator(_brief_not_blank)]
FiledBrief = Annotated[
    str, Field(min_length=1, max_length=MAX_FILED_BRIEF), AfterValidator(_brief_not_blank)
]
Acceptance = Annotated[str, Field(max_length=MAX_ACCEPTANCE)]
Priority = Annotated[int, Field(ge=-1000, le=1000)]
MaxAttempts = Annotated[int, Field(ge=1, le=20)]
Tools = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=grants.MAX_TOOLS)]
Ident = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_no_nul)]
# The tasks a task waits for: all of them must be done before it starts.
DependsOn = Annotated[
    list[Ident], Field(max_length=dependencies.MAX_DEPENDENCIES), AfterValidator(_each_once)
]
# A repository in any spelling ``normalize_remote`` understands, and a branch
# name. These only bound the input; the rules are in ``branches.settle``.
Repo = Annotated[str, Field(min_length=1, max_length=MAX_REMOTE)]
Branch = Annotated[str, Field(min_length=1, max_length=branches.MAX_BRANCH)]


class TaskSpec(BaseModel):
    """A new task. Also the body of ``POST /api/tasks``."""

    title: Title
    brief: Brief
    project_id: Ident | None = None
    machine: Ident | None = None
    priority: Priority = 0
    depends_on: DependsOn = []
    acceptance: Acceptance | None = None
    max_attempts: MaxAttempts = 3
    # Exact tool names the session may be granted while it holds the task.
    permitted_tools: Tools | None = None
    # For a task of a project that owns repositories: which one (needed
    # only when there are several) and the branch the work starts from
    # (default: the repository's default branch). See ``branches.py``.
    repo: Repo | None = None
    base_branch: Branch | None = None
    # A draft execution spec generated in the New task dialog
    # (docs/specs.md): done, of the same project and by the same creator.
    # It becomes the task's current spec.
    spec_id: Ident | None = None


class TaskPatch(BaseModel):
    """Only the fields present change; ``null`` clears an optional field
    (for ``repo`` and ``base_branch``: back to the default).

    There is no ``status`` here on purpose: a transition has rules and side
    effects that a title edit must never trigger by accident. Unknown fields
    are refused (422), so ``{"status": "done"}`` fails loudly instead of
    being silently ignored.
    """

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    brief: Brief | None = None
    project_id: Ident | None = None
    machine: Ident | None = None
    priority: Priority | None = None
    # The whole new list; [] when the task should wait for nothing.
    depends_on: DependsOn | None = None
    acceptance: Acceptance | None = None
    max_attempts: MaxAttempts | None = None
    permitted_tools: Tools | None = None
    # Only while the task is queued: once a session has the brief, the
    # branch it was told to work on must stay the task's branch.
    repo: Repo | None = None
    base_branch: Branch | None = None


class FiledTask(BaseModel):
    """What a session says about a task it files (MCP ``task_create``). Only
    the content: who runs it, where and with what is decided in ``file_task``,
    not by the session."""

    model_config = ConfigDict(extra="forbid")

    title: Title
    brief: FiledBrief
    acceptance: Acceptance | None = None
    # Only tasks of the session's own project.
    depends_on: DependsOn = []


# Fields that may not be cleared with null.
_REQUIRED = frozenset({"title", "brief", "priority", "max_attempts", "depends_on"})
# Fields that are not set as they come: together with the project they
# decide the task's branch (_branch_changes).
_BRANCH_FIELDS = frozenset({"repo", "base_branch"})


def check_actor(actor: Principal) -> None:
    """Refuse an actor the Board takes no writes from (``BOARD_ACTORS``)."""
    if actor.kind not in BOARD_ACTORS:
        raise Forbidden(f"a {actor.kind} cannot change the board")


def _check_tools_actor(actor: Principal, tools: list[str] | None) -> None:
    """Granting tools is the operator's decision alone. An orchestrator that
    could do it would turn "decide what runs next" into "decide what runs
    next, with whatever tools it likes". ``None`` grants nothing, so it passes."""
    if tools is not None and actor.kind != "human":
        raise Forbidden("only a human can set permitted_tools")


async def announce(db: AsyncSession, task: Task) -> None:
    """Tell open panels a task changed, once the transaction commits. Small
    on purpose: the panel re-reads the task list on a ``task`` frame."""
    await notify(db, "task", {"task_id": task.task_id, "status": task.status.value})


async def lock_task(db: AsyncSession, task_id: str) -> Task:
    """The task, locked until the transaction ends (``SELECT ... FOR UPDATE``).

    ``populate_existing`` re-reads the row even if this session already holds
    a copy: after waiting for another writer's lock, the old copy is stale.
    """
    task = await db.scalar(
        select(Task)
        .where(Task.task_id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if task is None:
        raise NotFound(f"no task {task_id!r}")
    return task


async def check_project(db: AsyncSession, project_id: str | None) -> None:
    """Work may be filed under ``project_id`` (None: no project, always fine).

    Raises:
        NotFound: no such project.
        Conflict: the project is archived (``project_archived``).
    """
    if project_id is None:
        return
    # populate_existing: the newest archived_at, never an older copy in the
    # session's identity map.
    project = await db.get(Project, project_id, populate_existing=True)
    if project is None:
        raise NotFound(f"no project {project_id!r}")
    projects.require_active(project)


async def create_task(db: AsyncSession, actor: Principal, spec: TaskSpec) -> Task:
    """Queue a new task.

    ``depends_on`` is checked for existence here and for completion at
    assign time: a plan is written before its first step runs, so queueing
    B before A is done is normal; starting B early is the error.
    """
    check_actor(actor)
    _check_tools_actor(actor, spec.permitted_tools)
    task = await _insert_task(db, actor, spec)
    if spec.spec_id is not None:
        await specs_store.attach_draft(db, actor, task, spec.spec_id)
    audit.record(
        db,
        actor,
        "task.create",
        target=task.task_id,
        payload=spec.model_dump(),
        detail=_create_detail(spec),
    )
    await announce(db, task)
    return task


async def file_task(
    db: AsyncSession, session: Principal, filed: FiledTask, *, settings: Settings
) -> Task:
    """A session files a task for work it found outside its own (MCP
    ``task_create``): a bug next to the code it changes, a missing test.

    The session chooses only what the task says. Who runs it, and with what,
    stays with the operator: the task is queued in the session's own project
    and repository, pinned to no machine (only pinned tasks can be claimed,
    so no session can take it), with no tool grants and the default
    priority. It may say which tasks of its own project come first. A human
    or the orchestrator reads it on the board, then assigns or cancels it.
    The brief ends with a note naming the session and the task it held.

    Raises:
        Forbidden: not a session, or a session that belongs to no project.
        NotFound: ``depends_on`` names a task the project does not have.
        TooManyRequests: this session filed ``task_create_per_hour`` tasks
            in the last hour.
    """
    if session.kind != "session" or session.session_id is None:
        raise Forbidden("only a session can file a task")
    if session.project_id is None:
        raise Forbidden("this session belongs to no Beacon project (map its repository first)")
    # Concurrent calls of one session queue up here, so they cannot all pass
    # the limit below at once. An advisory lock, not the session's row: ingest
    # and archiving lock that row first and a task second, the opposite of
    # what follows, and the two would deadlock.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.task_create'), hashtext(:session))"),
        {"session": session.session_id},
    )
    await dependencies.lock_named(db, filed.depends_on, project_id=session.project_id)
    # The task the session holds, kept from a delete until the new row points at it.
    origin = await db.scalar(
        select(Task.task_id)
        .join(Assignment, Assignment.task_id == Task.task_id)
        .where(Assignment.session_id == session.session_id, Assignment.released_at.is_(None))
        .with_for_update(read=True, key_share=True, of=Task)
    )
    remote = await db.scalar(
        select(AgentSession.git_remote).where(AgentSession.session_id == session.session_id)
    )
    filed_last_hour = await db.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.created_by_kind == "session",
            Task.created_by_id == session.session_id,
            Task.created_at > utcnow() - timedelta(hours=1),
        )
    )
    limit = settings.task_create_per_hour
    if filed_last_hour is not None and filed_last_hour >= limit:
        raise TooManyRequests(
            f"over {limit} tasks an hour from one session; "
            "note the rest in your report or the ledger"
        )
    spec = TaskSpec(
        title=filed.title,
        brief=filed.brief + _filed_note(session.session_id, origin),
        acceptance=filed.acceptance,
        project_id=session.project_id,
        depends_on=filed.depends_on,
        # The session's project owns this repository (that is how the
        # session got its project), so the task's branch starts there.
        repo=remote,
    )
    task = await _insert_task(db, session, spec, origin=origin)
    audit.record(
        db,
        session,
        "task.create",
        target=task.task_id,
        payload={**spec.model_dump(), "origin_task_id": origin},
        detail=audit.detail(
            "filed by a session",
            project=spec.project_id,
            depends_on=len(spec.depends_on) or None,
            origin=origin,
        ),
    )
    await announce(db, task)
    return task


def _create_detail(spec: TaskSpec) -> str | None:
    """Where a new task goes, never what it says (title, brief, acceptance).

    The project, dependency and spec were checked to exist, so they are
    Beacon's ids. The machine is any text the owner or the model typed:
    named only when it is shaped like a machine name, else just "pinned"."""
    machine = audit.if_matches(spec.machine, machines.MACHINE_NAME_RE)
    return audit.detail(
        project=spec.project_id,
        machine=machine,
        priority=spec.priority,
        depends_on=len(spec.depends_on) or None,
        spec=spec.spec_id,
        pinned=True if spec.machine is not None and machine is None else None,
    )


def _filed_note(session_id: str, origin: str | None) -> str:
    doing = f"while working on task {origin}" if origin else "while holding no task"
    return f"\n\n---\nFiled by Beacon session {session_id} {doing}."


async def _insert_task(
    db: AsyncSession, actor: Principal, spec: TaskSpec, *, origin: str | None = None
) -> Task:
    """Add ``spec`` as a queued task created by ``actor``. The caller has
    already decided that ``actor`` may; this checks what the spec names.
    ``origin``: the task the session held while it filed this one."""
    tools = grants.normalise_tools(spec.permitted_tools)
    await check_project(db, spec.project_id)
    await dependencies.lock_named(db, spec.depends_on)

    task_id = new_id()
    branch = await branches.settle(
        db,
        task_id=task_id,
        project_id=spec.project_id,
        repo=spec.repo,
        base_branch=spec.base_branch,
    )
    now = utcnow()
    task = Task(
        task_id=task_id,
        title=spec.title,
        brief=spec.brief,
        project_id=spec.project_id,
        machine=spec.machine,
        status=TaskStatus.QUEUED,
        priority=spec.priority,
        acceptance=spec.acceptance,
        acceptance_checks=[],
        attempts=0,
        max_attempts=spec.max_attempts,
        permitted_tools=tools,
        created_at=now,
        updated_at=now,
        created_by_kind=actor.kind,
        created_by_id=actor.id,
        origin_task_id=origin,
        **branches.columns(branch),
    )
    try:
        # A savepoint, so the one refusal below leaves the transaction usable.
        async with db.begin_nested():
            db.add(task)
            await db.flush()
    except IntegrityError as err:
        if violated_constraint(err) != "fk_tasks_project_id_projects":
            raise
        # The project was deleted after check_project read it: the same
        # refusal as one moment later.
        raise NotFound(f"no project {spec.project_id!r}") from None
    await dependencies.replace(db, task_id, spec.depends_on)
    return task


async def _branch_changes(db: AsyncSession, task: Task, patch: TaskPatch) -> dict[str, Any]:
    """What an edit does to the task's branch, as column changes.

    The branch is settled again, by the rules of a new task, whenever the
    edit names a repo or base branch or moves the task to another project.

    Raises:
        Conflict: the branch would change and the task is no longer queued.
    """
    sent = patch.model_fields_set
    project_id = patch.project_id if "project_id" in sent else task.project_id
    moved = project_id != task.project_id
    if not moved and not sent & _BRANCH_FIELDS:
        return {}
    # A field left out keeps its value, but only within the same project:
    # another project has other repositories and other branches.
    kept = None if moved else branches.of(task)
    repo = kept.repo if kept else None
    base_branch = kept.base_branch if kept else None
    if "repo" in sent:
        repo = patch.repo
    if "base_branch" in sent:
        base_branch = patch.base_branch
    settled = await branches.settle(
        db, task_id=task.task_id, project_id=project_id, repo=repo, base_branch=base_branch
    )
    changes = {
        name: value
        for name, value in branches.columns(settled).items()
        if getattr(task, name) != value
    }
    if changes and task.status is not TaskStatus.QUEUED:
        raise Conflict(
            "the repository and base branch can change only while the task is queued "
            f"(this one is {task.status.value})"
        )
    return changes


async def update_task(db: AsyncSession, actor: Principal, task_id: str, patch: TaskPatch) -> Task:
    """Edit a task. Editing a held task changes the next attempt only: the
    brief a session already received was a snapshot. Its branch is the
    exception: it can change only while the task is queued."""
    check_actor(actor)
    sent = patch.model_fields_set
    for name in sent & _REQUIRED:
        if getattr(patch, name) is None:
            raise Invalid(f"{name} cannot be cleared")
    if "permitted_tools" in sent:
        _check_tools_actor(actor, patch.permitted_tools)

    if patch.depends_on is not None:
        # Both before the task's own row: dependencies.py says why.
        await dependencies.lock_graph(db)
        await dependencies.lock_named(db, patch.depends_on)
    task = await lock_task(db, task_id)
    changes: dict[str, Any] = {}
    for name in sorted(sent - _BRANCH_FIELDS - {"depends_on"}):
        value = getattr(patch, name)
        if name == "permitted_tools":
            value = grants.normalise_tools(value)
        elif name == "project_id":
            await check_project(db, value)
        if getattr(task, name) != value:
            changes[name] = value
    changes.update(await _branch_changes(db, task, patch))
    depends_on = await _new_dependencies(db, task_id, patch)
    if not changes and depends_on is None:
        return task  # an empty or no-op PATCH changes nothing and audits nothing

    if "acceptance" in changes:
        # Ticks follow their criterion's text: a criterion whose text
        # changed loses its ticks, the others keep theirs.
        task.acceptance_checks = criteria.carry_over(
            task.acceptance_checks, criteria.parse(changes["acceptance"])
        )
    if "repo" in changes or "work_branch" in changes:
        # Its pull request is of the branch it leaves: once merged, it would
        # finish work done somewhere else.
        task.pull_id = None
    for name, value in changes.items():
        setattr(task, name, value)
    task.updated_at = utcnow()
    await db.flush()
    if depends_on is not None:
        await dependencies.replace(db, task_id, depends_on)
        changes["depends_on"] = depends_on  # for the audit row
    audit.record(
        db,
        actor,
        "task.update",
        target=task_id,
        payload=changes,
        # Which fields, never their new text.
        detail=audit.detail(changed=",".join(sorted(changes))),
    )
    await announce(db, task)
    return task


async def _new_dependencies(db: AsyncSession, task_id: str, patch: TaskPatch) -> list[str] | None:
    """The checked list an edit gives the task, or None when it changes
    nothing. The caller has locked the graph and the named tasks."""
    if patch.depends_on is None:
        return None
    current = (await dependencies.of_tasks(db, [task_id])).get(task_id, [])
    if {d.task_id for d in current} == set(patch.depends_on):
        return None
    await dependencies.check_no_circle(db, task_id, patch.depends_on)
    return patch.depends_on


async def list_tasks(
    db: AsyncSession,
    *,
    status: TaskStatus | None = None,
    project_id: str | None = None,
    machine: str | None = None,
    session_id: str | None = None,
    text: str | None = None,
    created_by: tuple[str, str] | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    newest_first: bool = False,
    limit: int = 500,
) -> tuple[Sequence[Task], dict[str, Assignment]]:
    """The board: live work before finished work, then best first (priority
    descending, then FIFO). Two queries (tasks, then their live leases),
    however many tasks there are.

    ``newest_first`` is the panel's order: inside each group the newest
    created first, then the most urgent. ``created_from`` (inclusive) and
    ``created_to`` (exclusive) keep the tasks created in that window.
    ``text`` keeps the tasks whose title or brief contains it (any case);
    ``created_by`` (kind, id) those that principal filed.

    The list is capped, and finished tasks never leave the table, so they
    sort last: otherwise enough old ones would push live work off the board.
    """
    query = select(Task).where(*_created_between(created_from, created_to))
    finished = Task.status.in_(TERMINAL_TASK_STATUSES)
    if status is not None:
        query = query.where(Task.status == status)
    if project_id is not None:
        query = query.where(Task.project_id == project_id)
    if machine is not None:
        query = query.where(Task.machine == machine)
    if text is not None:
        query = query.where(
            or_(
                Task.title.icontains(text, autoescape=True),
                Task.brief.icontains(text, autoescape=True),
            )
        )
    if created_by is not None:
        query = query.where(
            Task.created_by_kind == created_by[0], Task.created_by_id == created_by[1]
        )
    if session_id is not None:
        query = query.where(
            Task.task_id.in_(
                select(Assignment.task_id).where(
                    Assignment.session_id == session_id, Assignment.released_at.is_(None)
                )
            )
        )
    order = (
        (finished, Task.created_at.desc(), Task.priority.desc())
        if newest_first
        else (
            finished,
            # Live work: best first. Finished work: newest first, so a cap
            # keeps what happened lately, not what happened first.
            case((finished, 0), else_=Task.priority).desc(),
            case((finished, Task.updated_at)).desc().nulls_last(),
            Task.created_at,
        )
    )
    tasks = (await db.scalars(query.order_by(*order).limit(limit))).all()
    ids = [task.task_id for task in tasks]
    live = await db.scalars(
        select(Assignment).where(Assignment.task_id.in_(ids), Assignment.released_at.is_(None))
    )
    return tasks, {a.task_id: a for a in live}


def _created_between(
    created_from: datetime | None, created_to: datetime | None
) -> list[ColumnElement[bool]]:
    window: list[ColumnElement[bool]] = []
    if created_from is not None:
        window.append(Task.created_at >= created_from)
    if created_to is not None:
        window.append(Task.created_at < created_to)
    return window


async def count_tasks(
    db: AsyncSession,
    *,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> list[tuple[str | None, TaskStatus, int]]:
    """How many tasks there are, per project and status, all time (or
    created in the ``list_tasks`` window): one grouped query,
    ``(project_id, status, count)`` rows (project None: tasks of no
    project). Unlike ``list_tasks`` nothing is capped, so finished work is
    counted in full."""
    rows = await db.execute(
        select(Task.project_id, Task.status, func.count())
        .where(*_created_between(created_from, created_to))
        .group_by(Task.project_id, Task.status)
    )
    return [(project_id, status, count) for project_id, status, count in rows]
