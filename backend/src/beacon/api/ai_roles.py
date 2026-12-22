"""Settings -> AI: which model does which job, and the custom roles.

Human only and audited (``ai_role.created``, ``ai_role.changed``,
``ai_role.deleted``).
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field

from beacon.ai import roles
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.config import Settings
from beacon.models import AiRole

router = APIRouter(prefix="/settings/ai-roles", tags=["chat"], dependencies=[CurrentUser])


class AiRoleOut(BaseModel):
    role_id: str
    label: str
    description: str
    builtin: bool
    # The model is set by the environment: the panel shows it, never edits it.
    fixed: bool
    orchestrator: bool
    # Whether "Make orchestrator" is offered: not for a fixed role, nor for the
    # reviewer, whose models are on the review endpoint.
    can_orchestrate: bool
    # The operator's choice; None: the default.
    model: str | None
    # What the role runs on now (the choice, else the default); None: AI is off.
    effective_model: str | None
    # The models this role may choose: the offered ones its purpose allows
    # (BEACON_OPENROUTER_PURPOSES); the reviewer's are the review endpoint's.
    models: list[str]
    updated_at: datetime


class AiRolesOut(BaseModel):
    roles: list[AiRoleOut]
    # The models a new (custom, chat) role may choose.
    models: list[str]


class RoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: Annotated[str, Field(min_length=1, max_length=80)]
    label: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(max_length=500)] = ""
    model: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class RoleUpdate(BaseModel):
    """Only the fields sent change; ``model: null`` is back to the default."""

    model_config = ConfigDict(extra="forbid")

    model: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    orchestrator: bool | None = None
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    description: Annotated[str, Field(max_length=500)] | None = None


def _out(row: AiRole, settings: Settings, orchestrator: str | None) -> AiRoleOut:
    effective = roles.usable_choice(settings, row) or roles.default_model(
        settings, row.role_id, orchestrator
    )
    return AiRoleOut(
        role_id=row.role_id,
        label=row.label,
        description=row.description,
        builtin=row.builtin,
        fixed=row.role_id in roles.FIXED_MODEL,
        orchestrator=row.orchestrator,
        can_orchestrate=row.role_id not in roles.FIXED_MODEL and row.role_id != roles.REVIEWER,
        model=row.model,
        effective_model=effective,
        models=roles.models_for_role(settings, row.role_id),
        updated_at=row.updated_at,
    )


async def _all(db: Db, settings: Settings) -> AiRolesOut:
    rows = await roles.list_roles(db)  # first: it inserts the built-in roles
    orchestrator = await roles.orchestrator_model(db, settings)
    return AiRolesOut(
        roles=[_out(row, settings, orchestrator) for row in rows], models=settings.ai_model_list
    )


@router.get("", response_model=AiRolesOut)
async def list_roles(db: Db, settings: SettingsDep) -> AiRolesOut:
    return await _all(db, settings)


@router.post("", response_model=AiRolesOut, status_code=status.HTTP_201_CREATED)
async def create_role(
    body: RoleCreate, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> AiRolesOut:
    """409 for an id in use, 422 for a bad id or a model that is not offered."""
    await roles.create_role(
        db,
        actor,
        settings,
        role_id=body.role_id,
        label=body.label,
        description=body.description,
        model=body.model,
    )
    await db.commit()
    return await _all(db, settings)


@router.patch("/{role_id}", response_model=AiRolesOut)
async def update_role(
    role_id: UrlText, body: RoleUpdate, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> AiRolesOut:
    """409 for un-setting the orchestrator or renaming a built-in role, 422
    for a model that is not offered."""
    await roles.update_role(
        db,
        actor,
        settings,
        role_id,
        set_model="model" in body.model_fields_set,
        model=body.model,
        orchestrator=body.orchestrator,
        label=body.label,
        description=body.description,
    )
    await db.commit()
    return await _all(db, settings)


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(role_id: UrlText, db: Db, actor: HumanPrincipal) -> Response:
    """409 for a built-in role or the orchestrator."""
    await roles.delete_role(db, actor, role_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
