"""Deleting a task, for the panel's owner.

**A hard delete, refused while anything is still working on the task.**
The rows that belong to the task alone go with it, through the foreign
keys' ``ON DELETE CASCADE``: its attempts (``assignments``) and the tool
grants and briefs that hung off them (``directives``, ``tool_grants``), its
execution specs, its model review runs, drafts and submitted-review records.
Its ``task_result`` chunks in ``embeddings`` are deleted here (they have no
foreign key), so a search never finds a task that is gone.

One kind of row outlives it: a "task withdrawn" notice a release queued for
the session that held it and has not delivered yet. It is detached from the
task (and its attempt) and its reason becomes ``deleted``, so the session's
next hook still tells it the work is gone.

What is history stays and keeps pointing at the id: the audit log
(append-only; this delete adds a ``task.delete`` row), the ledger and the
session events never had a foreign key to the task. A soft delete would
have to be filtered out of every reader of ``tasks`` (the board, the
counts, the MCP tools, the lease sweep, the review queue), for a record the
audit row already keeps.

Refused (409, with a stable code) while:

* a session holds the task (``task_held``): the owner releases or cancels
  it first, so the session is told the work is no longer its own;
* a model review of it is queued or running (``run_open``), or a submitted
  review is on its way to GitHub (``submit_in_flight``);
* another task depends on it (``task_has_dependents``): ``depends_on`` is
  ``RESTRICT`` so a plan never loses a step under it.

**Concurrency.** Everything that leases the task (``assign_task``,
``claim_task``) or starts work on it (a model run, a spec generation, a
review draft) takes the task's row lock first (``service.lock_task``), and so
does this delete, before it reads anything it decides on; a new task that
depends on it reads it ``FOR SHARE``. Whichever comes second sees the first
one's outcome: an assign, a draft or a dependent after the delete finds no
task (404), a delete after the assign finds the lease (409). No lease
survives on a deleted task, and no write fails on a foreign key.
"""

from sqlalchemy import delete, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.board.leases import live_assignment
from beacon.board.tasks import lock_task
from beacon.domain.directives import DirectiveKind
from beacon.domain.tasks import HELD_TASK_STATUSES
from beacon.errors import Conflict, Forbidden
from beacon.models import Directive, Embedding, Task
from beacon.realtime.bus import notify
from beacon.reviews import jobs as review_jobs
from beacon.reviews import submit as review_submit


async def delete_task(db: AsyncSession, actor: Principal, task_id: str) -> None:
    """Delete the task and what belongs to it alone (see the module
    docstring); the caller commits.

    Raises:
        Forbidden: the actor is not the panel's owner.
        NotFound: no such task.
        Conflict: a session holds it, a review of it is open or on its way to
            GitHub, or another task depends on it.
    """
    if actor.kind != "human":
        raise Forbidden("only the operator deletes a task")
    # The lock first, then every read the decision depends on.
    task = await lock_task(db, task_id)
    if task.status in HELD_TASK_STATUSES or await live_assignment(db, task_id) is not None:
        raise Conflict("a session holds this task: release or cancel it first", code="task_held")
    # Stalled reviews are failed first: a dead process never holds the task.
    await review_jobs.fail_stale_runs(db, task_id)
    if await review_jobs.has_open_run(db, task_id):
        raise Conflict(review_jobs.RUN_OPEN, code="run_open")
    await review_submit.fail_stale_pending(db, task_id)
    if await review_submit.has_pending(db, task_id):
        raise Conflict(review_submit.SUBMIT_IN_FLIGHT, code="submit_in_flight")
    dependent = await db.scalar(select(Task.task_id).where(Task.depends_on == task_id).limit(1))
    if dependent is not None:
        raise Conflict(
            f"task {dependent} depends on this one: change or delete it first",
            code="task_has_dependents",
        )

    await db.execute(
        delete(Embedding).where(
            Embedding.source_kind == "task_result", Embedding.source_id == task_id
        )
    )
    await _keep_withdrawals(db, task_id)
    status, attempts = task.status.value, task.attempts
    await db.delete(task)
    await db.flush()
    audit.record(
        db,
        actor,
        "task.delete",
        target=task_id,
        # The task's own text (title, brief) is the owner's words: left out.
        detail=audit.detail(status=status, attempts=attempts),
    )
    # The panel re-reads its task lists on a "task" frame.
    await notify(db, "task", {"task_id": task_id, "status": "deleted"})


async def _keep_withdrawals(db: AsyncSession, task_id: str) -> None:
    """Detach the task's undelivered "task withdrawn" notices from it, so the
    cascade leaves them for the session's next hook, now saying ``deleted``."""
    await db.execute(
        update(Directive)
        .where(
            Directive.task_id == task_id,
            Directive.kind == DirectiveKind.WITHDRAW_TASK.value,
            Directive.delivered_at.is_(None),
            Directive.cancelled_at.is_(None),
        )
        .values(
            task_id=None,
            assignment_id=None,
            payload=Directive.payload.op("||")(literal({"reason": "deleted"}, JSONB)),
        )
    )
