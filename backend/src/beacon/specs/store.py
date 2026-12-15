"""Reading spec rows, and attaching a draft to a new task.

Kept apart from ``specs.service`` because the board uses it
(``board.service.create_task`` attaches a draft; the board list shows each
task's marks) while ``specs.service`` uses the board (task locks, the
``task`` frame): one direction each, no import cycle.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.errors import Conflict, NotFound
from beacon.models import ExecutionSpec, Task
from beacon.specs.content import OPEN_STATUSES, SpecStatus, inputs_sha

# A draft nobody attached is deleted after this long (specs.jobs), and is no
# longer attachable from then on even if the cleanup has not run yet.
DRAFT_TTL: Final = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class BoardMark:
    """What a board card shows of a task's spec."""

    # The current spec's complexity; None: no spec yet.
    complexity: str | None
    # The newest generation's status (a Regenerate in progress shows here).
    status: str


@dataclass(frozen=True, slots=True)
class TaskSpecs:
    """A task's spec as the detail page shows it."""

    # The current spec, else the newest generation (the first one, while
    # it runs or after it failed); None: never generated.
    shown: ExecutionSpec | None
    # A generation newer than the current spec: a Regenerate that is
    # queued, running, or failed (the current spec stays meanwhile).
    regeneration: ExecutionSpec | None


async def locked(db: AsyncSession, spec_id: str) -> ExecutionSpec | None:
    """The spec, locked until the transaction ends; None if there is none.
    Writers lock the spec's task first (the board's order: the task, then
    what hangs off it)."""
    spec: ExecutionSpec | None = await db.scalar(
        select(ExecutionSpec)
        .where(ExecutionSpec.spec_id == spec_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return spec


async def current(db: AsyncSession, task_id: str) -> ExecutionSpec | None:
    spec: ExecutionSpec | None = await db.scalar(
        select(ExecutionSpec)
        .where(ExecutionSpec.task_id == task_id, ExecutionSpec.is_current)
        .execution_options(populate_existing=True)
    )
    return spec


def is_stale(spec: ExecutionSpec, task: Task) -> bool:
    """True when ``task``'s title, brief or acceptance changed since ``spec``
    read them: the panel's "stale" mark, and the note a session gets."""
    return inputs_sha(task.title, task.brief, task.acceptance) != spec.inputs_sha


async def deliverable(db: AsyncSession, task_id: str) -> ExecutionSpec | None:
    """The spec a session taking the task gets (board delivery, MCP
    ``task_spec``): the current one, done, as the owner last left it. A
    queued, running or failed generation, or an older one, never is."""
    spec = await current(db, task_id)
    return spec if spec is not None and spec.status == SpecStatus.DONE else None


@dataclass(frozen=True, slots=True)
class Rating:
    """What a session's task list shows of a task's current spec."""

    complexity: str | None
    model_tier: str | None


async def ratings(db: AsyncSession, task_ids: list[str]) -> dict[str, Rating]:
    """The current spec's complexity and model tier of each task that has
    one: one query for the whole list."""
    if not task_ids:
        return {}
    rows = await db.execute(
        select(ExecutionSpec.task_id, ExecutionSpec.complexity, ExecutionSpec.model_tier).where(
            ExecutionSpec.task_id.in_(task_ids),
            ExecutionSpec.is_current,
            ExecutionSpec.status == SpecStatus.DONE,
        )
    )
    # task_id is never NULL here (the IN filter); the check narrows the type.
    return {
        task_id: Rating(complexity, tier)
        for task_id, complexity, tier in rows
        if task_id is not None
    }


async def open_generation(db: AsyncSession, task_id: str) -> ExecutionSpec | None:
    spec: ExecutionSpec | None = await db.scalar(
        select(ExecutionSpec).where(
            ExecutionSpec.task_id == task_id, ExecutionSpec.status.in_(OPEN_STATUSES)
        )
    )
    return spec


async def for_task(db: AsyncSession, task_id: str) -> TaskSpecs:
    """The task's current spec and its newest generation."""
    newest: ExecutionSpec | None = await db.scalar(
        select(ExecutionSpec)
        .where(ExecutionSpec.task_id == task_id)
        .order_by(ExecutionSpec.created_at.desc(), ExecutionSpec.spec_id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if newest is None or newest.is_current:
        return TaskSpecs(shown=newest, regeneration=None)
    now_current = await current(db, task_id)
    if now_current is None:
        return TaskSpecs(shown=newest, regeneration=None)
    return TaskSpecs(shown=now_current, regeneration=newest)


async def board_marks(db: AsyncSession, task_ids: list[str]) -> dict[str, BoardMark]:
    """Each task's board mark: one grouped query for the whole list."""
    if not task_ids:
        return {}
    # The status of the newest generation: the first of the statuses
    # ordered newest first (Postgres arrays count from 1).
    newest_status: Any = func.array_agg(
        aggregate_order_by(
            ExecutionSpec.status, ExecutionSpec.created_at.desc(), ExecutionSpec.spec_id.desc()
        )
    )[1]
    # max() over at most one row: FILTER keeps only the current spec's.
    current_complexity = func.max(ExecutionSpec.complexity).filter(ExecutionSpec.is_current)
    rows = await db.execute(
        select(ExecutionSpec.task_id, current_complexity, newest_status)
        .where(ExecutionSpec.task_id.in_(task_ids))
        .group_by(ExecutionSpec.task_id)
    )
    return {
        task_id: BoardMark(complexity=complexity, status=status)
        for task_id, complexity, status in rows
    }


async def attach_draft(db: AsyncSession, actor: Principal, task: Task, spec_id: str) -> None:
    """Make draft ``spec_id`` the current spec of ``task``, just created by
    ``actor`` (the caller commits).

    Raises:
        NotFound: no such spec.
        Conflict: (code ``spec_not_attachable``) the spec is not a draft any
            more, another principal generated it, it was generated for
            another project, it is not done, or it expired.
    """
    spec = await locked(db, spec_id)
    if spec is None:
        raise NotFound(f"no spec {spec_id!r}")
    refusal = _attach_refusal(spec, actor, task)
    if refusal is not None:
        raise Conflict(refusal, code="spec_not_attachable")
    spec.task_id = task.task_id
    spec.is_current = True
    audit.record(
        db,
        actor,
        "task.spec_attach",
        target=task.task_id,
        payload={"spec_id": spec.spec_id, "model": spec.model, **counts(spec)},
        detail=audit.detail(spec=spec.spec_id, model=spec.model, complexity=spec.complexity),
    )


def _attach_refusal(spec: ExecutionSpec, actor: Principal, task: Task) -> str | None:
    if spec.task_id is not None:
        return "that spec belongs to a task already"
    if (spec.created_by_kind, spec.created_by_id) != (actor.kind, actor.id):
        return "that spec was generated by someone else"
    if spec.project_id is None or spec.project_id != task.project_id:
        return "that spec was generated for another project"
    if spec.status != SpecStatus.DONE:
        return f"that spec is {spec.status}, not generated"
    if spec.created_at < utcnow() - DRAFT_TTL:
        return "that draft expired; generate the spec again"
    return None


def counts(spec: ExecutionSpec) -> dict[str, int]:
    """How long each section is: what the audit records of a spec's content
    (never the text itself)."""
    return {
        "approach": len(spec.approach),
        "tests": len(spec.tests),
        "risks": len(spec.risks),
        "open_questions": len(spec.open_questions),
        "sources": len(spec.sources),
    }
