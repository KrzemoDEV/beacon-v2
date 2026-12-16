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
from beacon.api.deps import CurrentUser, Db, SettingsDep
from beacon.api.params import UrlText
from beacon.api.schemas import (
    EventPage,
    EventSummary,
    MachineSessionStats,
    ProjectSessionStats,
    SessionDetail,
    SessionStats,
    SessionSummary,
    StatusCounts,
)
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.sessions import acknowledge_session, summarize
from beacon.domain.status import ALERT_STATUSES, SessionStatus
from beacon.errors import NotFound, Unprocessable
from beacon.hub import Message
from beacon.machines import MACHINE_NAME
from beacon.models import AgentSession, Event, Machine, Project, Timestamp
from beacon.realtime.bus import follower, rehydrator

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
    [summary] = await summarize(db, [row], settings)
    return {"type": "session", "session": summary.model_dump(mode="json")}


@follower("session")
async def _session_stats_message(db: AsyncSession, settings: Settings) -> Message:
    """The counts to send after a batch of ``session`` frames, so a panel never re-reads them."""
    stats = await compute_stats(db, settings)
    return {"type": "session_stats", "stats": stats.model_dump(mode="json")}


LIST_LIMIT = 500


async def _require_machine(db: AsyncSession, name: str) -> None:
    """404 for a machine name nothing knows, so a typo is not mistaken for "a machine with no
    sessions". A machine counts as known by its enrollment (revoked ones keep their sessions) or
    by a session that reported under the name."""
    known = await db.scalar(
        select(
            or_(
                exists().where(Machine.name == name),
                exists().where(AgentSession.machine == name),
            )
        )
    )
    if not known:
        raise NotFound("unknown machine")


@router.get("", response_model=list[SessionSummary])
async def list_sessions(
    db: Db,
    settings: SettingsDep,
    project: Annotated[UrlText | None, Query()] = None,
    machine: Annotated[str | None, Query(pattern=MACHINE_NAME)] = None,
    include_unlinked: Annotated[bool, Query()] = False,
    # Not named `status`: that is the fastapi module imported above.
    only_status: Annotated[SessionStatus | None, Query(alias="status")] = None,
) -> list[SessionSummary]:
    """Newest activity first; ``?project=<slug>`` keeps one project's sessions,
    ``?machine=<name>`` one machine's and ``?status=<status>`` one status, all filtered
    before the cap of ``LIST_LIMIT`` so a tab can reach sessions beyond the newest page.

    Only sessions that belong to a project are listed, unless
    ``?include_unlinked=true`` (a repo removed from its project leaves
    sessions behind with no project)."""
    query = select(AgentSession).order_by(AgentSession.last_event_received_at.desc())
    if not include_unlinked:
        # Filter before LIST_LIMIT so unlinked rows never crowd out linked ones.
        query = query.where(AgentSession.project_id.is_not(None))
    if only_status is not None:
        query = query.where(AgentSession.status == only_status)
    if machine is not None:
        await _require_machine(db, machine)
        query = query.where(AgentSession.machine == machine)
    if project is not None:
        # Raises NotFound (a 404) for an unknown slug, so a typo is not
        # mistaken for "a project with no sessions".
        found = await projects.get_by_slug(db, project)
        query = query.where(AgentSession.project_id == found.project_id)
    rows = list(await db.scalars(query.limit(LIST_LIMIT)))
    return await summarize(db, rows, settings)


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


async def compute_stats(db: AsyncSession, settings: Settings) -> SessionStats:
    """True counts over every linked session (the ones the list shows, without its cap of
    ``LIST_LIMIT``), grouped in the database: overall, per project and per machine."""
    stale, alerting = _stale(utcnow(), settings.stale_after_seconds), _alerting()
    rows = await db.execute(
        select(
            AgentSession.project_id,
            AgentSession.machine,
            AgentSession.status,
            func.count(),
            func.count().filter(stale),
            func.count().filter(alerting),
            func.min(AgentSession.last_event_received_at).filter(alerting),
        )
        .outerjoin(Project, Project.project_id == AgentSession.project_id)
        .where(AgentSession.project_id.is_not(None))
        .group_by(AgentSession.project_id, AgentSession.machine, AgentSession.status)
    )
    total: Counter[SessionStatus] = Counter()
    per_project: dict[str, Counter[SessionStatus]] = {}
    stale_per_project: Counter[str] = Counter()
    per_machine: dict[str, Counter[SessionStatus]] = {}
    stale_per_machine: Counter[str] = Counter()
    alerting_per_machine: Counter[str] = Counter()
    oldest_per_machine: dict[str, datetime] = {}
    alerting_count = 0
    oldest_alert_at: datetime | None = None
    for project_id, machine, row_status, count, stale_count, alerting_rows, oldest in rows:
        assert project_id is not None  # the WHERE above keeps linked sessions only
        total[row_status] += count
        per_project.setdefault(project_id, Counter())[row_status] += count
        stale_per_project[project_id] += stale_count
        per_machine.setdefault(machine, Counter())[row_status] += count
        stale_per_machine[machine] += stale_count
        alerting_per_machine[machine] += alerting_rows
        alerting_count += alerting_rows
        if oldest is not None:
            if oldest_alert_at is None or oldest < oldest_alert_at:
                oldest_alert_at = oldest
            if machine not in oldest_per_machine or oldest < oldest_per_machine[machine]:
                oldest_per_machine[machine] = oldest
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
        by_machine=[
            MachineSessionStats(
                machine=machine,
                by_status=StatusCounts.build(counts),
                stale=stale_per_machine[machine],
                alerting=alerting_per_machine[machine],
                oldest_alert_at=oldest_per_machine.get(machine),
            )
            for machine, counts in sorted(per_machine.items())
        ],
    )


@router.get("/stats", response_model=SessionStats)
async def session_stats(db: Db, settings: SettingsDep) -> SessionStats:
    """The same counts a ``session_stats`` frame carries (see ``compute_stats``)."""
    return await compute_stats(db, settings)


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
async def get_session(session_id: UrlText, db: Db, settings: SettingsDep) -> SessionDetail:
    row = await _require_session(db, session_id)
    recent = await _events_page(db, session_id, before=None, limit=RECENT_EVENTS, turns=None)
    totals = await db.execute(
        select(func.count(), func.count().filter(Event.hook_event_name == PROMPT_HOOK)).where(
            Event.session_id == session_id
        )
    )
    event_count, turn_count = totals.one()
    [summary] = await summarize(db, [row], settings, full_message=True)
    # `**summary.model_dump()` unpacks the summary's fields as keyword
    # arguments, so the detail is "the summary plus what only the page needs".
    return SessionDetail(
        **summary.model_dump(),
        recent_events=recent.events,
        event_count=event_count,
        turn_count=turn_count,
    )


@router.get("/{session_id}/events", response_model=EventPage)
async def list_events(
    session_id: UrlText,
    db: Db,
    before: Annotated[UrlText | None, Query()] = None,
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
    session_id: UrlText, body: AckRequest, db: Db, settings: SettingsDep
) -> SessionSummary:
    """Silence this session's alert until an event newer than the one the
    user saw. Idempotent."""
    row = await acknowledge_session(db, session_id, body.seen_event_received_at, settings)
    await db.commit()
    [summary] = await summarize(db, [row], settings)
    return summary
