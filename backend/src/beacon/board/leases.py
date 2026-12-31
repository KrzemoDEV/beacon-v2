"""A task's leases: assigning and claiming it, the brief that reaches the
session, releasing it, status moves, the session's result and its
acceptance criteria, and the next directive of a session.

The rules every Board service follows (actor checks, ``DomainError``, one
audit row, no commit, the task row locked first) are in ``tasks.py``.
"""

from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit, project_counts
from beacon.auth.principals import SYSTEM, Principal
from beacon.board import (
    branches,
    dependencies,
    directive_render,
    directives,
    grants,
    messages,
    tasks,
)
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain import criteria
from beacon.domain.directives import DirectiveKind
from beacon.domain.reviews import PrState
from beacon.domain.status import SessionStatus, is_stale, quiet_deadline
from beacon.domain.tasks import (
    HELD_TASK_STATUSES,
    OUTCOME_FOR_STATUS,
    TASK_TRANSITIONS,
    AssignmentOutcome,
    TaskStatus,
)
from beacon.errors import Conflict, Forbidden, Invalid, NotFound
from beacon.hookout.compose import BUDGETS, DEFAULT_BUDGET
from beacon.ids import new_id
from beacon.models import AgentSession, Assignment, Directive, ExecutionSpec, Pull, Task
from beacon.specs import store as specs_store
from beacon.worker import jobs

ReportOutcome = Literal["done", "blocked", "failed"]
# done goes to review, always: a human (or a confirmed action) judges the
# result against the task's acceptance criteria.
REPORT_STATUS: dict[str, TaskStatus] = {
    "done": TaskStatus.REVIEW,
    "blocked": TaskStatus.BLOCKED,
    "failed": TaskStatus.FAILED,
}


def lease_expires_at(
    claimed_at: datetime,
    last_event_received_at: datetime,
    stale_after: timedelta,
    tool_call_since: datetime | None = None,
) -> datetime:
    """When a live lease runs out. Not stored: every event the session sends
    pushes it further, so a session that keeps working keeps its task. It is
    the board's own staleness rule, so "gone dark" has one definition:
    ``stale_after`` is the session's project's threshold (else the server
    default), the same one its ``stale`` flag uses; a tool call in flight
    stretches it to ``TOOL_CALL_MAX`` after the call started."""
    return quiet_deadline(max(claimed_at, last_event_received_at), stale_after, tool_call_since)


async def live_assignment(db: AsyncSession, task_id: str) -> Assignment | None:
    return await db.scalar(
        select(Assignment).where(Assignment.task_id == task_id, Assignment.released_at.is_(None))
    )


async def assign_task(
    db: AsyncSession,
    actor: Principal,
    task_id: str,
    session_id: str,
    *,
    settings: Settings,
    knowledge: str | None = None,
) -> Task:
    """Lease a queued task to one session, on behalf of the operator or the
    orchestrator (``_assign`` has the checks)."""
    tasks.check_actor(actor)
    task, _ = await _assign(db, actor, task_id, session_id, settings=settings, knowledge=knowledge)
    return task


async def check_startable(db: AsyncSession, actor: Principal, task: Task) -> None:
    """The checks of ``assign_task`` that need no session, for a task a new
    session is about to be started for (``board/task_starts.py``): it is
    queued, its dependencies are done and attempts remain. The rest is checked
    when the session's first event leases the task to it."""
    tasks.check_actor(actor)
    _check_assignable(task, actor, task.task_id, claimed_by_session=False)
    await _check_task_ready(db, task)


async def claim_task(
    db: AsyncSession,
    session: Principal,
    task_id: str,
    *,
    settings: Settings,
    knowledge: str | None = None,
) -> tuple[Task, Directive]:
    """A session takes a queued task for itself (MCP ``task_claim``).

    The session may take only a task pinned to its own machine, and only one
    without tool grants: handing out tools is the operator's decision alone
    (``_check_tools_actor``). Everything else ``assign_task`` checks applies
    too. The brief is delivered at once, as the returned directive, because
    the session asked for it. Needs the board switched on: without briefs
    there would be nothing to hand over.
    """
    if session.kind != "session" or session.session_id is None:
        raise Forbidden("only a session can claim a task")
    if not settings.directives_enabled:
        raise Conflict("the board is switched off on this server")
    task, directive = await _assign(
        db,
        session,
        task_id,
        session.session_id,
        settings=settings,
        knowledge=knowledge,
        claimed_by_session=True,
    )
    if directive is None:  # not reachable with directives on; keeps the type honest
        raise Conflict("the brief could not be queued")
    return task, directive


async def _assign(
    db: AsyncSession,
    actor: Principal,
    task_id: str,
    session_id: str,
    *,
    settings: Settings,
    knowledge: str | None = None,
    claimed_by_session: bool = False,
) -> tuple[Task, Directive | None]:
    """Lease a queued task to one session.

    ``knowledge`` is text the caller chose to go with the brief (the pack of
    ``retrieval/pack.py``). The board only carries it: it imports nothing
    from the AI side, so whoever may reach the embedder builds it.

    Checks, each a different way the assignment would be wrong: the task is
    queued; the session exists and is not done (nor stale, unless the
    operator assigns: a quiet session that is still open may be handed work,
    and the lease then waits ``stale_after`` for its next event); the machine and
    project match; a dependency is done; attempts remain; the session holds
    no other task. The claim itself is a conditional UPDATE (``WHERE status =
    'queued'``) that must return one row, backed by two partial unique
    indexes, so of two concurrent assigns exactly one wins.
    """
    task = await tasks.lock_task(db, task_id)
    _check_assignable(task, actor, task_id, claimed_by_session=claimed_by_session)
    session = await db.get(AgentSession, session_id, populate_existing=True)
    if session is None:
        raise NotFound(f"no session {session_id!r}")
    now = utcnow()
    await _check_session_live(db, session, now, settings, allow_stale=actor.kind == "human")
    _check_session_fits(task, session)
    await _check_task_ready(db, task)
    await _check_session_free(db, session_id)

    assignment, directive = await _claim(
        db, actor, task, session, settings=settings, now=now, knowledge=knowledge
    )
    await _clear_session_ticks(db, task)
    if claimed_by_session and directive is not None:
        await _deliver_now(db, task, assignment, directive, now)
    audit.record(
        db,
        actor,
        "task.claim" if claimed_by_session else "task.assign",
        target=task_id,
        payload={"session_id": session_id},
        # Session ids are the reporter's choice: named only when id-shaped.
        detail=audit.detail(session=audit.if_matches(session_id)),
    )
    await tasks.announce(db, task)
    return task, directive


def _check_assignable(
    task: Task, actor: Principal, task_id: str, *, claimed_by_session: bool
) -> None:
    """The task itself may be handed out: it is queued and, when a session
    claims it, pinned to that session's machine and free of tool grants."""
    if claimed_by_session and (task.machine is None or task.machine != actor.machine_name):
        # Not "wrong machine": work pinned elsewhere, or to nobody, is simply
        # not visible to this session, so nothing can be learned about it.
        raise NotFound(f"no task {task_id!r} for this machine")
    if claimed_by_session and task.permitted_tools:
        raise Forbidden("this task carries tool grants: the operator assigns it")
    if task.status is not TaskStatus.QUEUED:
        raise Conflict(f"only a queued task can be assigned (this one is {task.status.value})")


async def _check_session_live(
    db: AsyncSession,
    session: AgentSession,
    now: datetime,
    settings: Settings,
    *,
    allow_stale: bool,
) -> None:
    """The session has not ended and has reported recently enough (by its
    project's staleness threshold), unless ``allow_stale``: the operator
    knows the session is still open (a terminal left idle for a while)."""
    if session.status is SessionStatus.DONE:
        raise Conflict("that session has ended")
    if session.archived_at is not None:
        raise Conflict("that session is archived")
    if allow_stale:
        return
    stale_after = await project_counts.stale_after_for(db, session.project_id, settings.stale_after)
    if is_stale(
        session.status,
        session.last_event_received_at,
        now,
        stale_after,
        session.tool_call_since,
    ):
        raise Conflict("that session is stale (it has not reported recently)")


def _check_session_fits(task: Task, session: AgentSession) -> None:
    """The session runs on the task's machine and in its project, when the
    task names them."""
    if task.machine is not None and task.machine != session.machine:
        raise Conflict(
            f"task is pinned to machine {task.machine!r}, session is on {session.machine!r}"
        )
    if task.project_id is not None and task.project_id != session.project_id:
        raise Conflict("the session belongs to a different project than the task")


async def _check_task_ready(db: AsyncSession, task: Task) -> None:
    """Every task it depends on is done and it has attempts left."""
    waits_for = (await dependencies.of_tasks(db, [task.task_id])).get(task.task_id, [])
    for parent in waits_for:
        if parent.status is not TaskStatus.DONE:
            raise Conflict(
                f"depends on task {parent.task_id}, which is {parent.status.value}, not done"
            )
    if task.attempts >= task.max_attempts:
        raise Conflict(
            f"already attempted {task.attempts} times (max_attempts={task.max_attempts})"
        )


async def _check_session_free(db: AsyncSession, session_id: str) -> None:
    """The session holds no other task."""
    held = await db.scalar(
        select(Assignment.task_id).where(
            Assignment.session_id == session_id, Assignment.released_at.is_(None)
        )
    )
    if held is not None:
        raise Conflict(f"that session already holds task {held}")


async def _claim(
    db: AsyncSession,
    actor: Principal,
    task: Task,
    session: AgentSession,
    *,
    settings: Settings,
    now: datetime,
    knowledge: str | None,
) -> tuple[Assignment, Directive | None]:
    """Move the task to assigned and create its assignment (and the brief and
    grants, ``_on_assigned``), all or nothing; a lost race is a Conflict."""
    # A SAVEPOINT around every write: if the insert below loses a race on a
    # unique index, the task's UPDATE is undone with it, even for a caller
    # that catches the Conflict and commits something else.
    try:
        async with db.begin_nested():
            claimed = await db.scalar(
                update(Task)
                .where(Task.task_id == task.task_id, Task.status == TaskStatus.QUEUED)
                .values(status=TaskStatus.ASSIGNED, attempts=Task.attempts + 1, updated_at=now)
                .returning(Task.task_id)
            )
            if claimed is None:
                raise Conflict("the task was claimed by someone else")
            assignment = Assignment(
                assignment_id=new_id(),
                task_id=task.task_id,
                session_id=session.session_id,
                machine=session.machine,
                claimed_at=now,
            )
            db.add(assignment)
            await db.flush()
            directive = await _on_assigned(
                db,
                actor,
                task,
                assignment,
                settings=settings,
                now=now,
                knowledge=knowledge,
                budget=BUDGETS.get(session.tool, DEFAULT_BUDGET),
            )
    except IntegrityError:
        raise Conflict("the task or the session was assigned at the same moment") from None
    return assignment, directive


async def _clear_session_ticks(db: AsyncSession, task: Task) -> None:
    """Reload the task after the claim's UPDATE and clear the session's
    ticks on its acceptance checks: they spoke for the work of an earlier
    attempt. The owner's checks stay."""
    await db.refresh(task)
    if task.acceptance_checks:
        task.acceptance_checks = criteria.clear_session_ticks(task.acceptance_checks)
        await db.flush()


async def _deliver_now(
    db: AsyncSession, task: Task, assignment: Assignment, directive: Directive, now: datetime
) -> None:
    """Count the brief as delivered: a claiming session gets it in its own
    tool result, so no hook has to carry it, and a hook that did would hand
    the same brief over twice."""
    await directives.claim(db, directive.directive_id, None, now)
    assignment.delivered_at = now
    task.status = TaskStatus.IN_PROGRESS
    task.updated_at = now
    await db.flush()


async def _on_assigned(
    db: AsyncSession,
    actor: Principal,
    task: Task,
    assignment: Assignment,
    *,
    settings: Settings,
    now: datetime,
    knowledge: str | None,
    budget: int,
) -> Directive | None:
    """What else an assignment creates: the brief to deliver (when
    directives are on; it is returned) and the tool grants (when the task has
    an allowlist).

    The brief carries the task's execution spec when it has a deliverable one
    (``specs_store.deliverable``): whole if it fits the ``budget`` of the
    session's hooks next to the brief, else as a pointer to ``task_spec``.
    """
    # A withdrawal still waiting from an earlier attempt of this task on this
    # session would now contradict the new brief.
    await directives.cancel(
        db,
        now=now,
        task_id=task.task_id,
        session_id=assignment.session_id,
        kinds=[DirectiveKind.WITHDRAW_TASK],
    )
    spec = await specs_store.deliverable(db, task.task_id)
    payload = brief_payload(task, spec, knowledge=knowledge)
    # The id first: the whole-or-pointer decision measures the brief with the
    # fence tag it will really carry.
    directive_id = directives.new_directive_id()
    payload["spec_sent"] = directive_render.spec_delivery(payload, budget, directive_id)
    directive = await directives.queue(
        db,
        actor,
        DirectiveKind.ASSIGN_TASK,
        payload,
        session_id=assignment.session_id,
        task_id=task.task_id,
        assignment_id=assignment.assignment_id,
        settings=settings,
        now=now,
        directive_id=directive_id,
    )
    # Grants only when permissions are on: like briefs, nothing is stored
    # while the switch is off, so turning it on never activates old grants.
    if settings.permissions_enabled:
        for tool in grants.parse_tools(task.permitted_tools):
            db.add(
                grants.new_grant(
                    assignment.assignment_id,
                    tool,
                    actor,
                    reason="assignment",
                    now=now,
                    ttl=timedelta(seconds=settings.tool_grant_ttl_seconds),
                )
            )
        await db.flush()
    return directive


def brief_payload(
    task: Task, spec: ExecutionSpec | None, *, knowledge: str | None
) -> dict[str, Any]:
    """What an assign directive of ``task`` carries, before ``spec_sent`` is
    decided: also what the panel's prompt preview renders. ``spec`` is the
    task's deliverable spec (``specs_store.deliverable``), noted as stale
    when the task changed since it was written."""
    branch = branches.of(task)
    spec_text = None
    if spec is not None:
        spec_text = directive_render.spec_text(spec, stale=specs_store.is_stale(spec, task))
    return {
        "task_id": task.task_id,
        "title": task.title,
        "brief": task.brief,
        "acceptance": task.acceptance,
        "knowledge": knowledge,
        "branch": asdict(branch) if branch is not None else None,
        "spec": spec_text,
    }


async def end_attempt(
    db: AsyncSession,
    actor: Principal,
    task: Task,
    outcome: AssignmentOutcome,
    *,
    tell_session: bool,
    settings: Settings,
) -> Assignment | None:
    """Release the task's live lease, if any, recording why. Idempotent.

    Also ends everything that hangs off the lease: its tool grants, and any
    brief not yet delivered. ``tell_session``: if the brief *was* delivered,
    queue a ``withdraw_task`` so the session learns the work is no longer its
    own (not when the session itself reported, or has ended).
    """
    now = utcnow()
    # RETURNING an entity: SQLAlchemy builds the Assignment object from the
    # row the UPDATE changed, in the same round trip.
    released: Assignment | None = await db.scalar(
        update(Assignment)
        .where(Assignment.task_id == task.task_id, Assignment.released_at.is_(None))
        .values(released_at=now, outcome=outcome.value)
        .returning(Assignment)
        .execution_options(populate_existing=True)
    )
    if released is None:
        return None
    await _on_released(db, actor, task, released, tell_session=tell_session, settings=settings)
    return released


async def _on_released(
    db: AsyncSession,
    actor: Principal,
    task: Task,
    assignment: Assignment,
    *,
    tell_session: bool,
    settings: Settings,
) -> None:
    """End what hung off the lease: a brief not yet delivered is cancelled;
    one already delivered gets a ``withdraw_task`` when ``tell_session``."""
    now = assignment.released_at or utcnow()
    await grants.revoke_for_assignment(db, assignment.assignment_id, now)
    await directives.cancel(
        db, now=now, assignment_id=assignment.assignment_id, kinds=[DirectiveKind.ASSIGN_TASK]
    )
    if tell_session and assignment.delivered_at is not None:
        await directives.queue(
            db,
            actor,
            DirectiveKind.WITHDRAW_TASK,
            {"task_id": task.task_id, "title": task.title, "reason": assignment.outcome},
            session_id=assignment.session_id,
            task_id=task.task_id,
            assignment_id=assignment.assignment_id,
            settings=settings,
            now=now,
        )


async def release_task(
    db: AsyncSession, actor: Principal, task_id: str, *, settings: Settings
) -> Task:
    """Take the work back from its session and put it back in the queue.

    ``attempts`` is kept: the session did get a go, and refunding it would
    let a task be released around its retry bound forever.
    """
    tasks.check_actor(actor)
    task = await tasks.lock_task(db, task_id)
    if task.status not in HELD_TASK_STATUSES:
        raise Conflict(f"a {task.status.value} task is not held by any session")
    await end_attempt(
        db, actor, task, AssignmentOutcome.RELEASED, tell_session=True, settings=settings
    )
    task.status = TaskStatus.QUEUED
    task.updated_at = utcnow()
    await db.flush()
    audit.record(db, actor, "task.release", target=task_id)
    await tasks.announce(db, task)
    return task


def _check_result(result: str | None) -> None:
    if result is not None and len(result) > tasks.MAX_RESULT:
        raise Invalid(f"result is longer than {tasks.MAX_RESULT} characters")


def _allowed(current: TaskStatus) -> str:
    return ", ".join(sorted(s.value for s in TASK_TRANSITIONS[current])) or "nothing"


async def _move(
    db: AsyncSession,
    actor: Principal,
    task: Task,
    target: TaskStatus,
    result: str | None,
    *,
    tell_session: bool,
    settings: Settings,
) -> bool:
    """Move ``task`` to ``target`` (already locked). False when it was
    already there (idempotent: only the result is updated)."""
    current = task.status
    if target is current:
        if result is not None:
            task.result = result
            task.updated_at = utcnow()
        return False
    if target not in TASK_TRANSITIONS[current]:
        raise Conflict(
            f"cannot move a {current.value} task to {target.value} (allowed: {_allowed(current)})"
        )
    if current in HELD_TASK_STATUSES and target not in HELD_TASK_STATUSES:
        await end_attempt(
            db,
            actor,
            task,
            OUTCOME_FOR_STATUS[target],
            tell_session=tell_session,
            settings=settings,
        )
    task.status = target
    if result is not None:
        task.result = result
    task.updated_at = utcnow()
    return True


async def set_task_status(
    db: AsyncSession,
    actor: Principal,
    task_id: str,
    status: TaskStatus,
    result: str | None = None,
    *,
    settings: Settings,
) -> Task:
    """Move a task through its lifecycle (``domain/tasks.TASK_TRANSITIONS``).

    An illegal move is a ``Conflict`` naming the allowed ones; re-asserting
    the current status is idempotent. Leaving a held state ends the attempt,
    with the new status as the assignment's outcome.
    """
    tasks.check_actor(actor)
    _check_result(result)
    if status is TaskStatus.ASSIGNED:
        raise Invalid("assign a task to a session with the assign action, not by status")
    task = await tasks.lock_task(db, task_id)
    previous = task.status
    moved = await _move(db, actor, task, status, result, tell_session=True, settings=settings)
    await db.flush()
    if moved or result is not None:
        audit.record(
            db,
            actor,
            "task.status",
            target=task_id,
            payload={"from": previous.value, "to": status.value, "result": result},
            detail=audit.detail(
                "result given" if result else None, from_=previous.value, to=status.value
            ),
        )
        await tasks.announce(db, task)
    return task


async def finish_merged(db: AsyncSession, task: Task) -> bool:
    """Move ``task`` (locked) from ``review`` to ``done`` when its pull
    request is merged: the merge is the end of the review, whoever made it.
    True when it moved (the caller announces the task and commits)."""
    if task.status is not TaskStatus.REVIEW or task.pull_id is None:
        return False
    state = await db.scalar(select(Pull.state).where(Pull.pull_id == task.pull_id))
    if state != PrState.MERGED.value:
        return False
    task.status = TaskStatus.DONE
    task.updated_at = utcnow()
    await db.flush()
    audit.record(
        db,
        SYSTEM,
        "task.status",
        target=task.task_id,
        payload={"from": TaskStatus.REVIEW.value, "to": TaskStatus.DONE.value, "result": None},
        detail=audit.detail(
            "pull request merged", from_=TaskStatus.REVIEW.value, to=TaskStatus.DONE.value
        ),
    )
    return True


async def held_task(db: AsyncSession, session: Principal) -> tuple[Task, Assignment]:
    """The task ``session`` holds and its live lease, the task locked: what a
    session's own-task tools (``task_report``, ``task_spec``) act on. There
    is no task id to pass, so a session can reach no other task.

    Raises:
        Forbidden: not a session, or the lease is another machine's.
        NotFound: the session holds no task.
        Conflict: the lease ended between the lookup and the lock.
    """
    if session.kind != "session" or session.session_id is None:
        raise Forbidden("only a session holds a task")
    held = await db.scalar(
        select(Assignment.task_id).where(
            Assignment.session_id == session.session_id, Assignment.released_at.is_(None)
        )
    )
    if held is None:
        raise NotFound("this session holds no task")
    task = await tasks.lock_task(db, held)
    # Re-checked under the task's lock: the lease may have been released
    # between the lookup above and the lock.
    lease = await db.scalar(
        select(Assignment)
        .where(
            Assignment.task_id == task.task_id,
            Assignment.session_id == session.session_id,
            Assignment.released_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    if lease is None or task.status not in HELD_TASK_STATUSES:
        raise Conflict("this session no longer holds that task")
    if session.machine_name is not None and lease.machine != session.machine_name:
        raise Forbidden("the lease belongs to another machine")
    return task, lease


async def report_result(
    db: AsyncSession,
    session: Principal,
    outcome: ReportOutcome,
    result: str,
    *,
    settings: Settings,
    criteria_met: list[int] | None = None,
) -> Task:
    """A worker session reports on the task it holds (MCP ``task_report``).

    There is no task id argument: the session acts on its own live lease
    and nothing else, so it can enumerate nothing. A session that lost its
    lease (released, swept) holds nothing and is refused. ``result`` is
    truncated, not refused: losing a long report would be worse.

    ``criteria_met`` (the numbers ``n`` of the acceptance criteria the work
    meets) replaces the session's ticks of this task; None leaves them as
    they are. It writes the session's column only, never the owner's. A
    number the task has no criterion for refuses the whole report, so the
    session can correct it and report again.
    """
    if session.kind != "session" or session.session_id is None:
        raise Forbidden("only a session can report on its task")
    target = REPORT_STATUS[outcome]
    result = result[: tasks.MAX_RESULT]

    task, lease = await held_task(db, session)

    if criteria_met is not None:
        await _tick_for_session(db, task, lease, set(criteria_met))
    previous = task.status
    await _move(db, session, task, target, result, tell_session=False, settings=settings)
    if outcome == "done" and task.work_branch is not None and settings.github_enabled:
        # The work is pushed (or should be): find the branch's pull request,
        # or open it. In this transaction, so no report is left without it.
        await jobs.enqueue(db, branches.PR_LINK_JOB, {"task_id": task.task_id})
    await db.flush()
    audit.record(
        db,
        session,
        "task.report",
        target=task.task_id,
        payload={
            "from": previous.value,
            "outcome": outcome,
            "result": result,
            "criteria_met": criteria_met,
        },
        # The session's words stay out: only that it wrote some.
        detail=audit.detail(
            "result given" if result else None,
            outcome=outcome,
            from_=previous.value,
            criteria_met=None if criteria_met is None else len(criteria_met),
            pr=await db.scalar(select(Pull.number).where(Pull.pull_id == task.pull_id)),
        ),
    )
    await tasks.announce(db, task)
    return task


async def _tick_for_session(db: AsyncSession, task: Task, lease: Assignment, met: set[int]) -> None:
    """Set the session's ticks of ``task`` to exactly ``met``.

    The session's numbers are those of the brief it was given: the
    acceptance text stored in this attempt's delivered ``assign_task``
    directive (a hook or ``task_claim`` delivered it; directives are never
    deleted). The owner may have edited ``acceptance`` since, so each number
    is mapped to today's criteria by its text (``criteria.match``): an item
    inserted above it cannot make the session tick a criterion it never saw.

    Raises:
        Invalid: a number names no criterion of the brief, a named
            criterion's text changed or is gone since the brief, or no brief
            was delivered (then there is nothing the numbers refer to).
    """
    current = criteria.parse(task.acceptance)
    current_met: set[int] = set()
    if met:
        payload = await db.scalar(
            select(Directive.payload).where(
                Directive.assignment_id == lease.assignment_id,
                Directive.kind == DirectiveKind.ASSIGN_TASK,
                Directive.delivered_at.is_not(None),
            )
        )
        if payload is None:
            raise Invalid(
                "Beacon delivered no brief for this attempt, so there are no numbered "
                "criteria to tick; report without criteria_met"
            )
        briefed = criteria.parse(payload.get("acceptance"))
        unknown = sorted(met - {c.n for c in briefed})
        if unknown:
            raise Invalid(
                f"no acceptance criterion {_numbers(unknown)}: your brief has {len(briefed)}, "
                "numbered [1], [2], ... in its acceptance criteria"
            )
        pairs = criteria.match([(c.n, c.text_sha) for c in briefed], current)
        changed = sorted(n for n in met if n - 1 not in pairs)
        if changed:
            raise Invalid(
                f"acceptance criterion {_numbers(changed)} was edited or removed on the board "
                "after you were briefed; report again without it"
            )
        current_met = {pairs[n - 1].n for n in met}
    now = utcnow()
    checks = task.acceptance_checks
    for criterion in current:
        at = now if criterion.n in current_met else None
        checks = criteria.set_tick(checks, criterion, "session", at, lease.session_id)
    task.acceptance_checks = checks


def _numbers(ns: list[int]) -> str:
    return ", ".join(map(str, ns))


async def check_criterion(
    db: AsyncSession, actor: Principal, task_id: str, n: int, checked: bool, text_sha: str
) -> Task:
    """The owner checks (or unchecks) acceptance criterion ``n`` of a task.

    Human only: the owner's column says a person looked at the work.
    ``text_sha`` is the hash of the criterion's text as the panel showed it;
    if the text changed since (an edit renumbered or reworded the criteria),
    the check would land on a criterion the owner never read, so it is
    refused. Idempotent: checking a checked criterion keeps its first time.

    Raises:
        Forbidden: the actor is not a human.
        NotFound: no such task, or no criterion ``n``.
        Conflict (``criteria_changed``): ``text_sha`` no longer matches.
    """
    if actor.kind != "human":
        raise Forbidden("only a human can check an acceptance criterion")
    task = await tasks.lock_task(db, task_id)
    found = criteria.parse(task.acceptance)
    if not 1 <= n <= len(found):
        raise NotFound(f"task {task_id!r} has no acceptance criterion {n}")
    criterion = found[n - 1]
    if criterion.text_sha != text_sha:
        raise Conflict(
            "the criterion's text changed since you read it; reload the task",
            code="criteria_changed",
        )
    before = task.acceptance_checks
    after = criteria.set_tick(before, criterion, "owner", utcnow() if checked else None)
    if after == before:
        return task  # already in that state: nothing to write or audit
    task.acceptance_checks = after
    task.updated_at = utcnow()
    await db.flush()
    audit.record(
        db,
        actor,
        "task.criteria_check",
        target=task_id,
        payload={"n": n, "checked": checked, "text": criterion.text},
        detail=audit.detail(n=n, checked=checked),
    )
    await tasks.announce(db, task)
    return task


async def deliver_next_directive(
    db: AsyncSession, session_id: str, hook: str, event_id: str, *, prompt: str | None = None
) -> Directive | None:
    """Claim the next directive ``hook`` can carry to this session, or None.
    ``prompt``: the text of a ``UserPromptSubmit`` (see ``directives.next_for``).

    Called by the directives contributor, inside the event's transaction. A
    brief is delivered only while its lease is live (checked under the
    task's lock, like every other write). Delivering it records
    ``assignments.delivered_at`` and moves the task ``assigned ->
    in_progress``, with ``system`` as the actor. An operator's reply belongs
    to no task: claiming it is the whole delivery (``messages``).
    """
    now = utcnow()
    directive = await directives.next_for(db, session_id, hook, now, prompt=prompt)
    if directive is None:
        return None
    task = lease = None
    if directive.kind == DirectiveKind.ASSIGN_TASK:
        if directive.task_id is None or directive.assignment_id is None:
            return None
        task = await tasks.lock_task(db, directive.task_id)
        lease = await db.scalar(
            select(Assignment)
            .where(
                Assignment.assignment_id == directive.assignment_id,
                Assignment.session_id == session_id,
                Assignment.released_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if lease is None or task.status not in HELD_TASK_STATUSES:
            return None  # the lease ended meanwhile; nothing to deliver
    if not await directives.claim(db, directive.directive_id, event_id, now):
        return None
    if task is not None and lease is not None:
        lease.delivered_at = now
        if task.status is TaskStatus.ASSIGNED:
            task.status = TaskStatus.IN_PROGRESS
        task.updated_at = now
        await db.flush()
        audit.record(
            db,
            SYSTEM,
            "task.deliver",
            target=task.task_id,
            payload={"session_id": session_id, "event_id": event_id},
            detail=audit.detail(session=audit.if_matches(session_id)),
        )
        await tasks.announce(db, task)
    if directive.kind == DirectiveKind.OPERATOR_MESSAGE:
        await messages.record_delivery(db, directive, event_id)
    return directive
