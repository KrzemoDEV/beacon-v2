"""Asking the session that did the work about its pull request.

The question is an operator reply (``board/messages.py``, with every rule
of it: directives on, a session Beacon can answer, no secret, a short
queue) to the session of the task's most recent assignment, prefixed with
the file and the line it is about (none: the whole pull request), the
branch and the pull request. Only the question and that one-line prefix
go: no diff or file content, so a question about the whole pull request
is as small as one about a line (``MAX_QUESTION_CHARS``). Nothing here
commits.
"""

from typing import Annotated, Final, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.board import messages
from beacon.board import service as board
from beacon.board.messages import SessionMessageIn
from beacon.config import Settings
from beacon.domain.directives import clean_message_text
from beacon.errors import Conflict, NotFound, Unprocessable
from beacon.models import Directive, Task
from beacon.reviews.service import NO_BRANCH, FilePath, LineNumber, check_human, last_session

MAX_QUESTION_CHARS: Final = 4_000


class ConsultIn(BaseModel):
    """A question for the session that did the work: about a file (and a
    line of it), or, without a path, about the whole pull request."""

    model_config = ConfigDict(extra="forbid")

    path: FilePath | None = None
    line: LineNumber | None = None
    question: Annotated[
        str, Field(min_length=1, max_length=MAX_QUESTION_CHARS), AfterValidator(clean_message_text)
    ]

    @model_validator(mode="after")
    def _line_needs_a_path(self) -> Self:
        if self.line is not None and self.path is None:
            raise ValueError("a line needs the path of its file")
        return self


async def consult(
    db: AsyncSession, actor: Principal, task_id: str, request: ConsultIn, *, settings: Settings
) -> Directive:
    """Ask the session that last held the task about a file, or about the
    whole pull request: an operator reply (``board/messages.py``, with its
    rules) naming the file and the line if any, the branch and the pull
    request.

    Raises:
        NotFound: no such task.
        Conflict: the task has no branch, no session ever held it, or the
            reply cannot be sent (``messages.send``).
        Unprocessable: the question cannot be sent (too long with its
            reference, or it looks like it holds a secret).
    """
    check_human(actor)
    task = await db.get(Task, task_id)
    if task is None:
        raise NotFound(f"no task {task_id!r}")
    if task.work_branch is None:
        raise Conflict(NO_BRANCH, code="no_branch")
    session_id = await last_session(db, task_id)
    if session_id is None:
        raise Conflict("no session has held this task yet: there is nobody to ask")
    try:
        message = SessionMessageIn(text=_question(task, request))
    except ValidationError as exc:
        raise Unprocessable(f"the question cannot be sent: {exc.errors()[0]['msg']}") from exc
    reply = await messages.send(db, actor, session_id, message, settings=settings)
    audit.record(
        db,
        actor,
        "review.consult",
        target=task_id,
        payload={"session_id": session_id, "message_id": reply.directive_id, "path": request.path},
        # The ids only: the question is the owner's text.
        detail=audit.detail(session=audit.if_matches(session_id), message=reply.directive_id),
    )
    await board.announce(db, task)
    return reply


def _question(task: Task, request: ConsultIn) -> str:
    pull = "" if task.pr_number is None else f" (PR #{task.pr_number})"
    if request.path is None:
        return f"About the pull request{pull} on branch {task.work_branch}: {request.question}"
    where = request.path if request.line is None else f"{request.path}:{request.line}"
    return f"About {where} on branch {task.work_branch}{pull}: {request.question}"
