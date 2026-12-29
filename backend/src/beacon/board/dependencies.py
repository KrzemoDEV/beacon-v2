"""What a task waits for, and the tasks linked to it.

``task_dependencies`` holds one row per "this task waits for that one"; a
task may wait for several, and starts only when all of them are done
(``leases._check_task_ready``). The rows form a graph without circles: in a
circle every task would wait for ever.

**Locks.** Writing a task's list reads each task it names ``FOR KEY SHARE``: a
delete of one (``deletion.py`` holds its row lock) either finishes first, and
the task is gone (404), or waits and then finds the new dependent (409). The
weakest lock that does this, because a delete also clears ``origin_task_id``
on the tasks filed from it, and that must not wait for us. For the same
reason an edit locks the tasks it names before its own row.

Only an *edit* can close a circle (nothing waits for a brand-new task yet),
and two edits of different tasks could each add half of one. So an edit
takes ``lock_graph`` first, before its own task's row: one order, no
deadlock. Services here never commit, like the rest of the Board.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from beacon.domain.task_order import Edge, order_of_work, through
from beacon.domain.tasks import TaskStatus
from beacon.errors import Invalid, NotFound
from beacon.models import Task, TaskDependency

# How many tasks one task may wait for.
MAX_DEPENDENCIES = 20
# How many tasks each group of `related` lists at most, the nearest first.
MAX_RELATED = 100


@dataclass(frozen=True, slots=True)
class Dependency:
    """A task another one waits for."""

    task_id: str
    title: str
    status: TaskStatus


@dataclass(frozen=True, slots=True)
class LinkedTask:
    """A task in the list of tasks related to another one."""

    task_id: str
    title: str
    status: TaskStatus
    created_at: datetime
    # The task between the two (None: linked directly).
    through: str | None


@dataclass(frozen=True, slots=True)
class RelatedTasks:
    # What must be done first and what waits for this task, however many
    # steps away, each in the order the work runs.
    before: list[LinkedTask]
    after: list[LinkedTask]
    # The task whose session filed this one, and the tasks filed from this one.
    filed_from: LinkedTask | None
    filed: list[LinkedTask]
    # A group was longer than MAX_RELATED.
    truncated: bool


async def lock_graph(db: AsyncSession) -> None:
    """One edit of dependencies at a time, until the transaction ends."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('beacon.tasks'), hashtext('dependencies'))")
    )


async def of_tasks(db: AsyncSession, task_ids: Collection[str]) -> dict[str, list[Dependency]]:
    """What each of ``task_ids`` waits for directly, oldest task first. One
    query; a task that waits for nothing has no key."""
    rows = await db.execute(
        select(TaskDependency.task_id, Task.task_id, Task.title, Task.status)
        .join(Task, Task.task_id == TaskDependency.depends_on)
        .where(TaskDependency.task_id.in_(task_ids))
        .order_by(Task.created_at, Task.task_id)
    )
    found: dict[str, list[Dependency]] = {}
    for waiting, task_id, title, status in rows:
        found.setdefault(waiting, []).append(Dependency(task_id, title, status))
    return found


async def lock_named(
    db: AsyncSession, depends_on: Sequence[str], *, project_id: str | None = None
) -> None:
    """The named tasks exist, and stay until the transaction ends.

    ``project_id``: they must also belong to that project. A task of another
    one answers exactly like an id that does not exist."""
    if not depends_on:
        return
    # Sorted, so two writers naming the same tasks lock them in one order.
    query = select(Task.task_id).where(Task.task_id.in_(depends_on)).order_by(Task.task_id)
    if project_id is not None:
        query = query.where(Task.project_id == project_id)
    found = set(await db.scalars(query.with_for_update(read=True, key_share=True)))
    missing = [task_id for task_id in depends_on if task_id not in found]
    if missing:
        raise NotFound(f"no task {missing[0]!r} to depend on")


async def check_no_circle(db: AsyncSession, task_id: str, depends_on: Sequence[str]) -> None:
    """``task_id`` may wait for ``depends_on``: none of them is the task or
    waits for it, directly or through others. Needs ``lock_graph``."""
    behind = await _reach(db, task_id, TaskDependency.depends_on, TaskDependency.task_id)
    if task_id in depends_on or not behind.isdisjoint(depends_on):
        raise Invalid("a task cannot depend on itself, directly or through others")


async def replace(db: AsyncSession, task_id: str, depends_on: Sequence[str]) -> None:
    """Store the task's list; the caller has checked it."""
    await db.execute(delete(TaskDependency).where(TaskDependency.task_id == task_id))
    db.add_all(TaskDependency(task_id=task_id, depends_on=other) for other in depends_on)
    await db.flush()


async def related(db: AsyncSession, task_id: str) -> RelatedTasks:
    """Every task linked to ``task_id``: the whole chain before and after it,
    and the tasks linked by who filed them.

    Raises:
        NotFound: no such task.
    """
    task = await db.get(Task, task_id, populate_existing=True)
    if task is None:
        raise NotFound(f"no task {task_id!r}")
    link = TaskDependency
    before, cut_before = await _chain(db, task_id, link.task_id, link.depends_on)
    after, cut_after = await _chain(db, task_id, link.depends_on, link.task_id)
    filed = list(
        await db.scalars(
            select(Task)
            .where(Task.origin_task_id == task_id)
            .order_by(Task.created_at.desc(), Task.task_id)
            .limit(MAX_RELATED + 1)
        )
    )
    origin = await db.get(Task, task.origin_task_id) if task.origin_task_id else None
    return RelatedTasks(
        before=before,
        after=after,
        filed_from=None if origin is None else _linked(origin, None),
        filed=[_linked(row, None) for row in filed[:MAX_RELATED]],
        truncated=cut_before or cut_after or len(filed) > MAX_RELATED,
    )


type _Column = InstrumentedAttribute[str]


async def _reach(
    db: AsyncSession, task_id: str, source: _Column, target: _Column, limit: int | None = None
) -> set[str]:
    """The tasks reached from ``task_id`` by following rows from ``source``
    to ``target``, any number of steps, the nearest first when limited.

    A recursive query: it starts with the direct links and keeps adding the
    links of what it found. ``UNION`` (not ``UNION ALL``) drops what it has
    already seen, so it ends even if the rows held a circle."""
    walk = select(target.label("task_id")).where(source == task_id).cte("walk", recursive=True)
    walk = walk.union(select(target).join(walk, source == walk.c.task_id))
    found = await db.scalars(select(walk.c.task_id).limit(limit))
    return set(found) - {task_id}


async def _chain(
    db: AsyncSession, task_id: str, source: _Column, target: _Column
) -> tuple[list[LinkedTask], bool]:
    """One direction of the chain in the order the work runs, and whether it
    was cut to ``MAX_RELATED`` tasks."""
    reached = await _reach(db, task_id, source, target, MAX_RELATED + 1)
    if not reached:
        return [], False
    inside = [*reached, task_id]
    edges: list[Edge] = [
        (waiting, waits_for)
        for waiting, waits_for in await db.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on)
            .where(TaskDependency.task_id.in_(inside), TaskDependency.depends_on.in_(inside))
            .order_by(TaskDependency.task_id, TaskDependency.depends_on)
        )
    ]
    # `through` walks away from the task, so "after" follows the edges backwards.
    outward = edges if source is TaskDependency.task_id else [(b, a) for a, b in edges]
    # It lists the nearest first: a cut drops the far end of the chain.
    steps = dict(list(through(task_id, outward).items())[:MAX_RELATED])
    rows = await db.scalars(
        select(Task).where(Task.task_id.in_(steps)).order_by(Task.created_at, Task.task_id)
    )
    tasks = {row.task_id: row for row in rows}
    ordered = order_of_work(list(tasks), edges)
    return [_linked(tasks[t], steps[t]) for t in ordered], len(reached) > MAX_RELATED


def _linked(task: Task, step: str | None) -> LinkedTask:
    return LinkedTask(task.task_id, task.title, task.status, task.created_at, step)
