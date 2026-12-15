"""The board: list sessions, count them, look at one and its history, acknowledge its alert."""

import base64
from collections import Counter
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import (
    ColumnElement,
    Float,
    Text,
    and_,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from beacon import projects
from beacon.agents.linking import started_by_beacon
from beacon.api.deps import CurrentUser, Db, SettingsDep
from beacon.api.schemas import (
    EventPage,
    EventSummary,
    ProjectSessionStats,
    SessionDetail,
    SessionStats,
    SessionSummary,
    StatusCounts,
)
from beacon.board.messages import reply_blocked
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.sessions import acknowledge_session
from beacon.domain.status import ALERT_STATUSES, SessionStatus
from beacon.errors import Unprocessable
from beacon.hub import Message
from beacon.models import AgentSession, Event, Project, Timestamp
from beacon.realtime.bus import rehydrator

# Every route in this router needs a logged-in user.
router = APIRouter(prefix="/sessions", tags=["sessions"], dependencies=[CurrentUser])

# How many events the detail carries; the full history is GET .../events.
RECENT_EVENTS = 50
EVENTS_DEFAULT_LIMIT = 100
EVENTS_MAX_LIMIT = 200
# The most rows one ``?turns=`` request returns, however long the turns are:
# an event's message may be thousands of characters.
TURNS_ROW_CAP = 500
MAX_TURNS = 50
# The hook that opens a turn.
PROMPT_HOOK = "UserPromptSubmit"


@rehydrator("session")
async def _session_message(db: AsyncSession, session_id: str, settings: Settings) -> Message | None:
    """Rebuild a session message too big for a notification."""
    row = await db.get(AgentSession, session_id)
    if row is None:
        return None
    summary = await _summary(db, row, settings)
    return {"type": "session", "session": summary.model_dump(mode="json")}


async def _summary(
    db: AsyncSession, row: AgentSession, settings: Settings, *, full_message: bool = False
) -> SessionSummary:
    linked = await started_by_beacon(db, [row.session_id])
    stale_after = await projects.stale_after_for(db, row.project_id, settings.stale_after)
    return SessionSummary.build(
        row,
        utcnow(),
        stale_after,
        started_by_beacon=bool(linked),
        full_message=full_message,
    )


LIST_LIMIT = 500


@router.get("", response_model=list[SessionSummary])
async def list_sessions(
    db: Db,
    settings: SettingsDep,
    project: Annotated[str | None, Query()] = None,
    include_unlinked: Annotated[bool, Query()] = False,
    # Not named `status`: that is the fastapi module imported above.
    only_status: Annotated[SessionStatus | None, Query(alias="status")] = None,
) -> list[SessionSummary]:
    """Newest activity first; ``?project=<slug>`` keeps one project's sessions and
    ``?status=<status>`` one status, filtered before the cap of ``LIST_LIMIT``
    so a tab can reach sessions beyond the newest page.

    Only sessions that belong to a project are listed, unless
    ``?include_unlinked=true`` (a repo removed from its project leaves
    sessions behind with no project)."""
    query = select(AgentSession).order_by(AgentSession.last_event_received_at.desc())
    if not include_unlinked:
        # Filter before LIST_LIMIT so unlinked rows never crowd out linked ones.
        query = query.where(AgentSession.project_id.is_not(None))
    if only_status is not None:
        query = query.where(AgentSession.status == only_status)
    if project is not None:
        # Raises NotFound (a 404) for an unknown slug, so a typo is not
        # mistaken for "a project with no sessions".
        found = await projects.get_by_slug(db, project)
        query = query.where(AgentSession.project_id == found.project_id)
    rows = list(await db.scalars(query.limit(LIST_LIMIT)))
    linked = await started_by_beacon(db, [row.session_id for row in rows])
    # Each session is judged by its own project's threshold, all loaded in
    # one query (never one per row).
    thresholds = await projects.stale_thresholds(
        db, [row.project_id for row in rows], settings.stale_after
    )
    now = utcnow()
    return [
        SessionSummary.build(
            row,
            now,
            thresholds.for_project(row.project_id),
            started_by_beacon=row.session_id in linked,
        )
        for row in rows
    ]


def _alerting() -> ColumnElement[bool]:
    """``domain.status.is_alerting`` as SQL, for counting without loading rows."""
    return and_(
        AgentSession.status.in_(ALERT_STATUSES),
        or_(
            AgentSession.acked_at.is_(None),
            AgentSession.acked_at < AgentSession.last_event_received_at,
        ),
    )


def _stale(now: datetime, default_seconds: int) -> ColumnElement[bool]:
    """``domain.status.is_stale`` as SQL: the project's own threshold, else the default.
    Needs ``projects`` outer-joined to ``sessions``."""
    threshold = func.make_interval(
        0, 0, 0, 0, 0, 0, cast(func.coalesce(Project.stale_after_seconds, default_seconds), Float)
    )
    return and_(
        AgentSession.status != SessionStatus.DONE,
        AgentSession.last_event_received_at < literal(now, Timestamp) - threshold,
    )


@router.get("/stats", response_model=SessionStats)
async def session_stats(db: Db, settings: SettingsDep) -> SessionStats:
    """True counts over every linked session (the ones the list shows, without its cap of
    ``LIST_LIMIT``), grouped in the database."""
    stale, alerting = _stale(utcnow(), settings.stale_after_seconds), _alerting()
    rows = await db.execute(
        select(
            AgentSession.project_id,
            AgentSession.status,
            func.count(),
            func.count().filter(stale),
            func.count().filter(alerting),
            func.min(AgentSession.last_event_received_at).filter(alerting),
        )
        .outerjoin(Project, Project.project_id == AgentSession.project_id)
        .where(AgentSession.project_id.is_not(None))
        .group_by(AgentSession.project_id, AgentSession.status)
    )
    total: Counter[SessionStatus] = Counter()
    per_project: dict[str, Counter[SessionStatus]] = {}
    stale_per_project: Counter[str] = Counter()
    alerting_count = 0
    oldest_alert_at: datetime | None = None
    for project_id, row_status, count, stale_count, alerting_rows, oldest in rows:
        assert project_id is not None  # the WHERE above keeps linked sessions only
        total[row_status] += count
        per_project.setdefault(project_id, Counter())[row_status] += count
        stale_per_project[project_id] += stale_count
        alerting_count += alerting_rows
        if oldest is not None and (oldest_alert_at is None or oldest < oldest_alert_at):
            oldest_alert_at = oldest
    return SessionStats(
        by_status=StatusCounts.build(total),
        stale=sum(stale_per_project.values()),
        alerting=alerting_count,
        oldest_alert_at=oldest_alert_at,
        by_project=[
            ProjectSessionStats(
                project_id=project_id,
                by_status=StatusCounts.build(counts),
                stale=stale_per_project[project_id],
            )
            for project_id, counts in sorted(per_project.items())
        ],
    )


# Events are ordered, and paged, by (received_at, event_id): received_at alone
# can be equal for several events, which would drop or repeat one at a page edge.
type EventKey = tuple[datetime, str]


def _event_key() -> ColumnElement[tuple[datetime, str]]:
    return tuple_(Event.received_at, Event.event_id)


def _key_value(key: EventKey) -> ColumnElement[tuple[datetime, str]]:
    return tuple_(literal(key[0], Timestamp), literal(key[1], Text))


def _encode_cursor(event: Event) -> str:
    # `|` cannot occur in the timestamp, so everything after the first one is the id.
    raw = f"{event.received_at.isoformat()}|{event.event_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> EventKey:
    try:
        stamp, separator, event_id = base64.urlsafe_b64decode(cursor).decode().partition("|")
        received_at = datetime.fromisoformat(stamp)
        # NUL cannot be stored in a Postgres text value, so the driver would fail on it.
        if not separator or received_at.tzinfo is None or "\x00" in event_id:
            raise ValueError("not a cursor")
        # Converting here, not in the database driver: an offset can push a valid
        # time outside datetime's range (OverflowError), which must not become a 500.
        received_at = received_at.astimezone(UTC)
    except (ValueError, OverflowError) as exc:  # bad base64 / UTF-8 / timestamp, or out of range
        raise Unprocessable("malformed cursor") from exc
    return received_at, event_id


async def _nth_latest_prompt(
    db: AsyncSession, session_id: str, turns: int, before: ColumnElement[bool] | None
) -> EventKey | None:
    """The key of the ``turns``-th most recent prompt older than the cursor, if any."""
    query = select(Event.received_at, Event.event_id).where(
        Event.session_id == session_id, Event.hook_event_name == PROMPT_HOOK
    )
    if before is not None:
        query = query.where(before)
    found = await db.execute(
        query.order_by(Event.received_at.desc(), Event.event_id.desc()).offset(turns - 1).limit(1)
    )
    row = found.first()
    return None if row is None else (row.received_at, row.event_id)


async def _prompts_before(db: AsyncSession, session_id: str, key: EventKey) -> int:
    count = await db.scalar(
        select(func.count()).where(
            Event.session_id == session_id,
            Event.hook_event_name == PROMPT_HOOK,
            _event_key() < _key_value(key),
        )
    )
    return count or 0


async def _summaries(db: AsyncSession, session_id: str, rows: list[Event]) -> list[EventSummary]:
    """``rows`` (newest first) as summaries, each prompt numbered over the whole session:
    the prompts older than the page, counted once, then the page's own in order."""
    if not any(row.hook_event_name == PROMPT_HOOK for row in rows):
        return [EventSummary.build(row) for row in rows]
    oldest = rows[-1]
    number = await _prompts_before(db, session_id, (oldest.received_at, oldest.event_id))
    numbered: dict[str, int] = {}
    for row in reversed(rows):
        if row.hook_event_name == PROMPT_HOOK:
            number += 1
            numbered[row.event_id] = number
    return [EventSummary.build(row, numbered.get(row.event_id)) for row in rows]


async def _events_page(
    db: AsyncSession, session_id: str, *, before: EventKey | None, limit: int, turns: int | None
) -> EventPage:
    """Up to ``limit`` events older than ``before``, newest first. With ``turns``, back to and
    including that many prompts instead, whatever ``limit`` says, but never more than
    ``TURNS_ROW_CAP`` rows."""
    older = None if before is None else _event_key() < _key_value(before)
    # tmux and transcript are large and EventSummary has no use for them: never load them.
    query = (select(Event).options(defer(Event.tmux), defer(Event.transcript))).where(
        Event.session_id == session_id
    )
    if older is not None:
        query = query.where(older)
    cutoff = None
    if turns is not None:
        cutoff = await _nth_latest_prompt(db, session_id, turns, older)
        if cutoff is not None:
            query = query.where(_event_key() >= _key_value(cutoff))
    cap = limit if turns is None else TURNS_ROW_CAP
    # One row more than asked for tells whether the page is the last.
    fetched = list(
        await db.scalars(
            query.order_by(Event.received_at.desc(), Event.event_id.desc()).limit(cap + 1)
        )
    )
    rows = fetched[:cap]
    more = len(fetched) > cap
    if cutoff is not None and rows and not more:
        # The turns window ended before the cap did: is there anything older?
        last = rows[-1]
        more = bool(
            await db.scalar(
                select(
                    exists().where(
                        Event.session_id == session_id,
                        _event_key() < _key_value((last.received_at, last.event_id)),
                    )
                )
            )
        )
    return EventPage(
        events=await _summaries(db, session_id, rows),
        next_cursor=_encode_cursor(rows[-1]) if more else None,
    )


async def _require_session(db: AsyncSession, session_id: str) -> AgentSession:
    row = await db.get(AgentSession, session_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown session")
    return row


@router.get("/{session_id}", response_model=SessionDetail)
async def get_session(session_id: str, db: Db, settings: SettingsDep) -> SessionDetail:
    row = await _require_session(db, session_id)
    recent = await _events_page(db, session_id, before=None, limit=RECENT_EVENTS, turns=None)
    totals = await db.execute(
        select(func.count(), func.count().filter(Event.hook_event_name == PROMPT_HOOK)).where(
            Event.session_id == session_id
        )
    )
    event_count, turn_count = totals.one()
    blocked = reply_blocked(row.tool, settings)
    summary = await _summary(db, row, settings, full_message=True)
    # `**summary.model_dump()` unpacks the summary's fields as keyword
    # arguments, so the detail is "the summary plus what only the page needs".
    return SessionDetail(
        **summary.model_dump(),
        recent_events=recent.events,
        event_count=event_count,
        turn_count=turn_count,
        can_reply=blocked is None,
        reply_blocked=blocked,
    )


@router.get("/{session_id}/events", response_model=EventPage)
async def list_events(
    session_id: str,
    db: Db,
    before: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=EVENTS_MAX_LIMIT)] = EVENTS_DEFAULT_LIMIT,
    turns: Annotated[int | None, Query(ge=1, le=MAX_TURNS)] = None,
) -> EventPage:
    """A session's events, newest first, ``limit`` at a time. Pass the last page's
    ``next_cursor`` as ``before`` for the next, older page; it is null on the last.

    ``turns=N`` returns every event back to and including the N-th most recent
    ``UserPromptSubmit`` instead (``limit`` is then ignored), so the open turn
    arrives whole however many tool calls it holds. A turn longer than
    ``TURNS_ROW_CAP`` (500) events is cut there: its oldest events follow through
    ``next_cursor``. With ``before``, the turns are counted from the cursor back.

    Messages are untrusted text, as everywhere on the board."""
    await _require_session(db, session_id)
    start = None if before is None else _decode_cursor(before)
    return await _events_page(db, session_id, before=start, limit=limit, turns=turns)


class AckRequest(BaseModel):
    # The `last_event_received_at` the panel was showing when the user
    # clicked. Acknowledging "now" instead could also silence an event that
    # arrived after the panel drew the row.
    seen_event_received_at: AwareDatetime


@router.post("/{session_id}/ack", response_model=SessionSummary)
async def acknowledge(
    session_id: str, body: AckRequest, db: Db, settings: SettingsDep
) -> SessionSummary:
    """Silence this session's alert until an event newer than the one the
    user saw. Idempotent."""
    row = await acknowledge_session(db, session_id, body.seen_event_received_at, settings)
    await db.commit()
    return await _summary(db, row, settings)
