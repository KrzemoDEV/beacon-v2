"""Replying to a session from the panel (the human principal only).

The routes are thin: the rules, the audit rows and the notifications live in
``beacon.board.messages``. A reply is a directive of kind
``operator_message``; ``message_id`` is its ``directive_id``.
"""

from collections.abc import Sequence
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.board import messages
from beacon.board.answers import Answer, answers_of
from beacon.board.messages import SessionMessageIn
from beacon.clock import utcnow
from beacon.domain.directives import MessageStatus, message_status
from beacon.models import Directive

router = APIRouter(prefix="/sessions", tags=["sessions"], dependencies=[CurrentUser])


class SessionMessage(BaseModel):
    message_id: str
    session_id: str
    # What the operator typed, after cleaning. Shown as plain text.
    text: str
    # What it answers, in the words of the session's question form; None for a
    # reply typed as text. Untrusted text: show it as text, never as markup.
    answers: list[Answer] | None
    # Derived from the timestamps: delivered, else cancelled, else expired
    # once expires_at has passed, else pending.
    status: MessageStatus
    created_at: datetime
    delivered_at: datetime | None
    expires_at: datetime
    # Who sent it: a principal kind, `human` from the panel.
    created_by: str

    @classmethod
    def build(cls, row: Directive, now: datetime, answers: list[Answer] | None) -> "SessionMessage":
        return cls(
            message_id=row.directive_id,
            session_id=row.session_id,
            text=row.payload["text"],
            answers=answers,
            status=message_status(
                delivered_at=row.delivered_at,
                cancelled_at=row.cancelled_at,
                expires_at=row.expires_at,
                now=now,
            ),
            created_at=row.created_at,
            delivered_at=row.delivered_at,
            expires_at=row.expires_at,
            created_by=row.created_by_kind,
        )


async def _built(db: AsyncSession, rows: Sequence[Directive]) -> list[SessionMessage]:
    answers = await answers_of(db, rows)
    now = utcnow()
    return [SessionMessage.build(row, now, answers.get(row.directive_id)) for row in rows]


@router.get("/{session_id}/messages")
async def list_messages(session_id: UrlText, db: Db) -> list[SessionMessage]:
    """The session's replies, newest first, at most 50 (every pending one
    is always among them)."""
    return await _built(db, await messages.recent(db, session_id))


@router.post("/{session_id}/messages", status_code=status.HTTP_201_CREATED)
async def send_message(
    session_id: UrlText,
    body: SessionMessageIn,
    db: Db,
    settings: SettingsDep,
    actor: HumanPrincipal,
) -> SessionMessage:
    """Reply to a session: the text reaches it with its next ``SessionStart``,
    ``Stop`` or ``UserPromptSubmit`` hook, if its machine accepts directives.
    409 when directives are switched off (nothing is stored)."""
    row = await messages.send(db, actor, session_id, body, settings=settings)
    await db.commit()
    [message] = await _built(db, [row])
    return message


@router.post("/{session_id}/messages/{message_id}/cancel")
async def cancel_message(
    session_id: UrlText, message_id: UrlText, db: Db, actor: HumanPrincipal
) -> SessionMessage:
    """Withdraw a reply that is still pending (409 once it was delivered,
    cancelled or expired)."""
    row = await messages.cancel(db, actor, session_id, message_id)
    await db.commit()
    [message] = await _built(db, [row])
    return message
