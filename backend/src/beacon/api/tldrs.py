"""Summaries of long texts, for the panel (the human principal only):
docs/summaries.md.

The panel names a text and never sends one. A summary that has to be written is
a worker job: the answer is 202 with the row, a ``tldr`` frame says when it
changed, and the panel reads it again. The rules live in ``beacon.tldr.service``.

The words are a model's over untrusted text: the panel shows them as text.
"""

from datetime import datetime

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.domain.tldrs import OPEN_TLDR_STATUSES, TldrKind, TldrStatus
from beacon.tldr import service
from beacon.tldr.content import TldrContent
from beacon.tldr.service import Shown, TldrRequest

router = APIRouter(prefix="/tldrs", tags=["tldrs"], dependencies=[CurrentUser])


class TldrOut(BaseModel):
    tldr_id: str
    kind: TldrKind
    ref: str
    status: TldrStatus
    # The text changed since the summary was asked for.
    stale: bool
    # The model that writes (or wrote) it.
    model: str
    # Once it is done, in both languages.
    content: TldrContent | None
    # Why it could not be written.
    error: str | None
    created_at: datetime
    finished_at: datetime | None


def _out(shown: Shown) -> TldrOut:
    row = shown.row
    return TldrOut(
        tldr_id=row.tldr_id,
        kind=TldrKind(row.kind),
        ref=row.ref,
        status=TldrStatus(row.status),
        stale=shown.stale,
        model=row.model,
        content=shown.content,
        error=row.error,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


@router.post(
    "",
    response_model=TldrOut,
    responses={status.HTTP_202_ACCEPTED: {"model": TldrOut, "description": "It is being written"}},
)
async def summarize(
    body: TldrRequest, db: Db, settings: SettingsDep, actor: HumanPrincipal, response: Response
) -> TldrOut:
    """The summary of a text as it is now: 200 with the stored one, 202 while it
    is written. 404: there is no such text, or none a model may read (a private,
    retracted or quarantined ledger entry). 409 ``ai_off``; 429
    ``tldr_rate_limited``."""
    shown = await service.request(db, actor, body, settings=settings)
    await db.commit()
    if shown.row.status in OPEN_TLDR_STATUSES:
        response.status_code = status.HTTP_202_ACCEPTED
    return _out(shown)


@router.get("/{tldr_id}", response_model=TldrOut)
async def get_tldr(tldr_id: UrlText, db: Db) -> TldrOut:
    """404 as well when the text it is of is gone."""
    return _out(await service.get(db, tldr_id))
