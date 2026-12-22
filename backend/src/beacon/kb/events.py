"""The ``kb`` notification kind: what open panels hear when the KB link's
state changes (PLAN-004 §2.9, CCR 3 of PLAN-007).

The payload is small and holds no page content:
``{"event", "project_id", "path"}``. A panel re-reads what it shows.

``adr_draft`` (an ADR request was made by an acceptance, or its draft or state
changed: generating, drafted, failed, published) adds ``request_id`` and
``state`` (the request's state),
never the draft's text.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from beacon.realtime.bus import notify

KIND = "kb"

SYNC = "sync"
CONFLICT = "conflict"
WRITTEN = "written"
ADR_CREATED = "adr_created"
ADR_FAILED = "adr_failed"
RESOLVED = "resolved"
ADR_DRAFT = "adr_draft"


async def announce(
    db: AsyncSession, event: str, *, project_id: str | None = None, path: str | None = None
) -> None:
    await notify(db, KIND, {"event": event, "project_id": project_id, "path": path})


async def announce_adr_draft(
    db: AsyncSession, *, project_id: str, request_id: int, state: str
) -> None:
    await notify(
        db,
        KIND,
        {
            "event": ADR_DRAFT,
            "project_id": project_id,
            "path": None,
            "request_id": request_id,
            "state": state,
        },
    )
