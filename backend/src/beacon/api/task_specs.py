"""Execution specs, for the panel (the human principal only): docs/specs.md.

A generation is a worker job, so requesting one answers 202 with the
queued spec; the panel follows it through the ``task`` frame of its task
(or the ``task_spec`` frame of a draft) and reads it again. The rules live
in ``beacon.specs.service``; ``DomainError`` becomes the HTTP status in
``main.py``.

Spec text is model output over agent-written data: the panel renders it as
text or Markdown without links.
"""

from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.board.service import Ident
from beacon.config import Settings
from beacon.models import ExecutionSpec, Task
from beacon.specs import service
from beacon.specs.content import (
    DisplayState,
    Source,
    SpecEdit,
    SpecStatus,
    display_state,
    inputs_sha,
)
from beacon.specs.service import DraftRequest
from beacon.specs.tiers import Complexity, ModelTier, tier_named

router = APIRouter(tags=["task-specs"], dependencies=[CurrentUser])


class SpecOut(BaseModel):
    spec_id: str
    # None: a draft (no task yet).
    task_id: str | None
    project_id: str | None
    # The task's spec the board shows (a draft is never current).
    is_current: bool
    status: SpecStatus
    # What the panel's pill says: generating, generated, edited or failed.
    state: DisplayState
    model: str
    inputs_sha: str
    # The task's title, brief or acceptance changed since the generation
    # read them (always false for a draft).
    stale: bool
    complexity: Complexity | None
    complexity_reason: str | None
    # Derived from complexity: S fast, M standard, L and XL strong.
    model_tier: ModelTier | None
    # The model configured for that tier (BEACON_AI_TIER_MODELS), if any.
    suggested_model: str | None
    approach: list[str]
    tests: list[str]
    risks: list[str]
    open_questions: list[str]
    sources: list[Source]
    # Why the generation failed.
    error: str | None
    created_at: datetime
    started_at: datetime | None
    # When it was generated (or failed).
    finished_at: datetime | None
    created_by_kind: str
    created_by_id: str
    edited_at: datetime | None
    edited_by_id: str | None


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Ident
    # The current spec holds your edits: true confirms that the new spec
    # replaces them (once it is generated).
    replace_edits: bool = False


def spec_out(spec: ExecutionSpec, task: Task | None, settings: Settings) -> SpecOut:
    """``spec`` as the API shows it; ``task`` is its task (None for a draft)."""
    stale = task is not None and (
        inputs_sha(task.title, task.brief, task.acceptance) != spec.inputs_sha
    )
    return SpecOut(
        spec_id=spec.spec_id,
        task_id=spec.task_id,
        project_id=spec.project_id,
        is_current=spec.is_current,
        status=spec.status,
        state=display_state(SpecStatus(spec.status), edited=spec.edited_at is not None),
        model=spec.model,
        inputs_sha=spec.inputs_sha,
        stale=stale,
        complexity=spec.complexity,
        complexity_reason=spec.complexity_reason,
        model_tier=spec.model_tier,
        suggested_model=_suggested_model(spec, settings),
        approach=spec.approach,
        tests=spec.tests,
        risks=spec.risks,
        open_questions=spec.open_questions,
        sources=spec.sources,
        error=spec.error,
        created_at=spec.created_at,
        started_at=spec.started_at,
        finished_at=spec.finished_at,
        created_by_kind=spec.created_by_kind,
        created_by_id=spec.created_by_id,
        edited_at=spec.edited_at,
        edited_by_id=spec.edited_by_id,
    )


def _suggested_model(spec: ExecutionSpec, settings: Settings) -> str | None:
    tier = None if spec.model_tier is None else tier_named(spec.model_tier)
    return None if tier is None else settings.ai_tiers[tier]


async def _out(db: AsyncSession, spec: ExecutionSpec, settings: Settings) -> SpecOut:
    task = None if spec.task_id is None else await db.get(Task, spec.task_id)
    return spec_out(spec, task, settings)


@router.post("/task-specs", response_model=SpecOut, status_code=status.HTTP_202_ACCEPTED)
async def create_draft(
    body: DraftRequest, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> SpecOut:
    """Generate a spec for a task the New task dialog has not created yet.
    Attach it with ``spec_id`` on ``POST /api/tasks``."""
    spec = await service.request_draft(db, actor, body, settings=settings)
    await db.commit()
    return spec_out(spec, None, settings)


@router.post(
    "/tasks/{task_id}/spec/generate",
    response_model=SpecOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_spec(
    task_id: str, body: GenerateRequest, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> SpecOut:
    """Generate (or regenerate) the task's spec. 409 ``spec_generating``
    while one is open, ``spec_edited`` when the current spec holds your
    edits and ``replace_edits`` is false, ``ai_off``; 422
    ``unknown_model``."""
    spec = await service.request_generation(
        db,
        actor,
        task_id,
        model=body.model,
        replace_edits=body.replace_edits,
        settings=settings,
    )
    await db.commit()
    return await _out(db, spec, settings)


@router.get("/task-specs/{spec_id}", response_model=SpecOut)
async def get_spec(spec_id: str, db: Db, settings: SettingsDep) -> SpecOut:
    return await _out(db, await service.get_spec(db, spec_id), settings)


@router.put("/task-specs/{spec_id}", response_model=SpecOut)
async def edit_spec(
    spec_id: str, body: SpecEdit, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> SpecOut:
    """Rewrite the spec's content. 409 ``spec_not_editable`` unless it is
    generated and current (or a draft), ``spec_generating`` while a new one
    of its task is being generated."""
    spec = await service.edit_spec(db, actor, spec_id, body)
    await db.commit()
    return await _out(db, spec, settings)


@router.delete("/tasks/{task_id}/spec", status_code=status.HTTP_204_NO_CONTENT)
async def delete_spec(task_id: str, db: Db, actor: HumanPrincipal) -> None:
    """Remove the task's spec with its earlier generations. Idempotent."""
    await service.delete_task_spec(db, actor, task_id)
    await db.commit()
