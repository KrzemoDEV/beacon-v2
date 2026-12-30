"""The tasks linked to a task, for its page in the panel (the human principal
only): what must be done before it, what waits for it, and what was filed
while a session worked on it. The rules are in ``board/dependencies.py``."""

from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from beacon.api.deps import CurrentUser, Db
from beacon.api.params import UrlText
from beacon.board import dependencies
from beacon.domain.tasks import TaskStatus

router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=[CurrentUser])


class RelatedTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task_id: str
    title: str
    status: TaskStatus
    created_at: datetime
    # For a task further along the chain: the task between it and the one
    # asked about. None: linked directly.
    through: str | None


class RelatedTasksOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # Everything that must be done first, and everything that waits for this
    # task, however many steps away; each in the order the work runs.
    before: list[RelatedTaskOut]
    after: list[RelatedTaskOut]
    # The task a session held when it filed this one.
    filed_from: RelatedTaskOut | None
    # The tasks sessions filed while they held this one, newest first.
    filed: list[RelatedTaskOut]
    # A group had more than 100 tasks: the nearest (or newest) are listed.
    truncated: bool


@router.get("/{task_id}/related")
async def related_tasks(task_id: UrlText, db: Db) -> RelatedTasksOut:
    return RelatedTasksOut.model_validate(await dependencies.related(db, task_id))
