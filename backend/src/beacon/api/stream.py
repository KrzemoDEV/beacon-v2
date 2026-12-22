"""GET /api/stream: live updates for the panel, as Server-Sent Events.

SSE is a long-lived HTTP response the server keeps writing to, one
``event:``/``data:`` block per message. The browser's ``EventSource``
reconnects on its own after a drop, and sends the login cookie like any
other same-origin request. Simpler than a WebSocket when data only flows
from server to browser.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from beacon.api.deps import CurrentLogin, CurrentUser, HubDep
from beacon.clock import utcnow
from beacon.hub import CLOSED, Hub

router = APIRouter(tags=["stream"], dependencies=[CurrentUser])

# Under the 30-60 s idle timeout reverse proxies apply by default.
HEARTBEAT_SECONDS = 15.0


def sse_frame(event: str, data: dict[str, Any], *, event_id: int | None = None) -> str:
    """One SSE block. A browser that reconnects sends the last ``event_id``
    it saw back as the ``Last-Event-ID`` header."""
    position = "" if event_id is None else f"id: {event_id}\n"
    return f"{position}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def event_stream(
    hub: Hub, login: str | None = None, heartbeat: float = HEARTBEAT_SECONDS
) -> AsyncIterator[str]:
    """The response body: an async generator, so each ``yield`` is sent to
    the browser as soon as it is produced. It ends when its login logs out
    (``Hub.end_login``); otherwise it is cancelled when the client
    disconnects, and ``subscribe``'s ``finally`` then removes the queue."""
    with hub.subscribe(login) as queue:
        # How long EventSource waits before reconnecting after a drop.
        yield "retry: 3000\n\n"
        yield sse_frame("hello", {"sent_at": utcnow().isoformat()})
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), heartbeat)
            except TimeoutError:
                yield sse_frame("heartbeat", {"sent_at": utcnow().isoformat()})
                continue
            if message is CLOSED:
                # The response ends here. The browser reconnects, and that
                # request, with the revoked cookie, gets a 401.
                return
            yield sse_frame(str(message.get("type", "message")), message)


@router.get("/stream")
async def stream(hub: HubDep, login: CurrentLogin) -> StreamingResponse:
    return StreamingResponse(
        event_stream(hub, login.id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Proxies like nginx buffer responses by default, which would hold
            # every SSE message back until the stream ends, i.e. forever.
            "X-Accel-Buffering": "no",
        },
    )
