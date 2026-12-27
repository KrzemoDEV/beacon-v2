"""The board: list sessions, count them, look at one and its history, acknowledge its alert,
archive it."""

import base64
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import (
    ColumnElement,
    Text,
    and_,
    exists,
    func,
    literal,
    not_,
    or_,
    select,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from beacon import projects
from beacon.agents.linking import tmux_session
from beacon.api.deps import CurrentUser, Db, HumanPrincipal, SettingsDep
from beacon.api.params import UrlText
from beacon.api.schemas import (
    MachineSessionStats,
    ProjectSessionStats,
    SessionStats,
    StatusCounts,
)
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.status import ANSWER_NOTICE, SessionStatus, turn_kind_for
from beacon.errors import NotFound, Unprocessable
from beacon.hub import Message
from beacon.machines import MACHINE_NAME
from beacon.models import AgentSession, Event, Machine, Timestamp
from beacon.realtime.bus import follower, rehydrator
from beacon.sessions.clauses import tally_sessions
from beacon.sessions.service import (
    acknowledge_session,
    archive_session,
    close_session,
    summarize,
    unarchive_session,
)
from beacon.sessions.views import (
    ArchiveResult,
    CloseResult,
    EventPage,
    EventSummary,
    OpenQuestion,
    SessionDetail,
    SessionSummary,
)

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
    archived: Annotated[bool, Query()] = False,
) -> list[SessionSummary]:
    """Newest activity first; ``?project=<slug>`` keeps one project's sessions,
    ``?machine=<name>`` one machine's and ``?status=<status>`` one status, all filtered
    before the cap of ``LIST_LIMIT`` so a tab can reach sessions beyond the newest page.

    Only sessions that belong to a project are listed, unless
    ``?include_unlinked=true`` (a repo removed from its project leaves
    sessions behind with no project). Archived sessions are left out;
    ``?archived=true`` lists them instead (and only them)."""
    query = select(AgentSession).order_by(AgentSession.last_event_received_at.desc())
    query = query.where(
        AgentSession.archived_at.is_not(None) if archived else AgentSession.archived_at.is_(None)
    )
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


async def compute_stats(db: AsyncSession, settings: Settings) -> SessionStats:
    """True counts over every linked, unarchived session (the ones the list shows, without
    its cap of ``LIST_LIMIT``), grouped in the database: overall, per project and per
    machine."""
    tallies = await tally_sessions(
        db,
        AgentSession.project_id.is_not(None) & AgentSession.archived_at.is_(None),
        now=utcnow(),
        default_stale=settings.stale_after,
    )
    total = tallies.total
    return SessionStats(
        by_status=StatusCounts.build(total.by_status),
        stale=total.stale,
        alerting=total.alerting,
        oldest_alert_at=total.oldest_alert_at,
        by_project=[
            ProjectSessionStats(
                project_id=project_id,
                by_status=StatusCounts.build(tally.by_status),
                stale=tally.stale,
            )
            for project_id, tally in sorted(tallies.by_project.items())
        ],
        by_machine=[
            MachineSessionStats(
                machine=machine,
                by_status=StatusCounts.build(tally.by_status),
                stale=tally.stale,
                alerting=tally.alerting,
                oldest_alert_at=tally.oldest_alert_at,
            )
            for machine, tally in sorted(tallies.by_machine.items())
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


def _opens_turn() -> ColumnElement[bool]:
    """``turn_kind_for(...) == "prompt"`` in SQL."""
    return and_(
        Event.hook_event_name == PROMPT_HOOK,
        not_(func.starts_with(func.coalesce(Event.message, ""), ANSWER_NOTICE)),
    )


async def _nth_latest_prompt(
    db: AsyncSession, session_id: str, turns: int, before: ColumnElement[bool] | None
) -> EventKey | None:
    """The key of the ``turns``-th most recent prompt older than the cursor, if any."""
    query = select(Event.received_at, Event.event_id).where(
        Event.session_id == session_id, _opens_turn()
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
            _opens_turn(),
            _event_key() < _key_value(key),
        )
    )
    return count or 0


async def _summaries(db: AsyncSession, session_id: str, rows: list[Event]) -> list[EventSummary]:
    """``rows`` (newest first) as summaries, each prompt numbered over the whole session:
    the prompts older than the page, counted once, then the page's own in order."""
    prompts = {
        row.event_id for row in rows if turn_kind_for(row.hook_event_name, row.message) == "prompt"
    }
    if not prompts:
        return [EventSummary.build(row) for row in rows]
    oldest = rows[-1]
    number = await _prompts_before(db, session_id, (oldest.received_at, oldest.event_id))
    numbered: dict[str, int] = {}
    for row in reversed(rows):
        if row.event_id in prompts:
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
    # tmux, transcript and the question form are large and EventSummary has no use for them:
    # never load them.
    unused = (defer(Event.tmux), defer(Event.transcript), defer(Event.question_form))
    query = select(Event).options(*unused).where(Event.session_id == session_id)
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


async def _open_question(db: AsyncSession, row: AgentSession) -> OpenQuestion | None:
    """The form a waiting session asks: that of its newest event, if it has one. Any later
    event (the answer, the next turn) closes it."""
    if row.status != SessionStatus.WAITING:
        return None
    newest = (
        await db.execute(
            select(Event.event_id, Event.question_form)
            .where(Event.session_id == row.session_id)
            .order_by(Event.received_at.desc(), Event.event_id.desc())
            .limit(1)
        )
    ).first()
    if newest is None or newest.question_form is None:
        return None
    return OpenQuestion(event_id=newest.event_id, **newest.question_form)


@router.get("/{session_id}", response_model=SessionDetail)
async def get_session(session_id: UrlText, db: Db, settings: SettingsDep) -> SessionDetail:
    row = await _require_session(db, session_id)
    recent = await _events_page(db, session_id, before=None, limit=RECENT_EVENTS, turns=None)
    totals = await db.execute(
        select(func.count(), func.count().filter(_opens_turn())).where(
            Event.session_id == session_id
        )
    )
    event_count, turn_count = totals.one()
    [summary] = await summarize(db, [row], settings, full_message=True)
    # `**summary.model_dump()` unpacks the summary's fields as keyword
    # arguments, so the detail is "the summary plus what only the page needs".
    return SessionDetail(
        **summary.model_dump(),
        question=await _open_question(db, row),
        recent_events=recent.events,
        event_count=event_count,
        turn_count=turn_count,
        tmux_session=await tmux_session(db, session_id),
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
    arrives whole however many tool calls it holds. (The notice that the operator
    answered a question from the panel opens no turn.) A turn longer than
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


@router.post("/{session_id}/archive", response_model=ArchiveResult)
async def archive(
    session_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> ArchiveResult:
    """Archive the session: it leaves the live lists and counts, the tasks it holds go back
    to the queue, and its machine's agent is asked to end it unless it has ended. The
    archive always goes ahead; ``kill`` says what happened on the machine (``sent``: a
    ``stop_session`` or ``kill_session`` action, ``action_id``, is on its way). Idempotent:
    an archived session answers ``kill: null``."""
    archived = await archive_session(db, actor, session_id, settings)
    await db.commit()
    [summary] = await summarize(db, [archived.row], settings)
    return ArchiveResult(session=summary, kill=archived.kill, action_id=archived.action_id)


@router.post("/{session_id}/close", response_model=CloseResult)
async def close(
    session_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> CloseResult:
    """End an archived session Beacon started: its machine's agent stops it and removes its
    tmux session (or kills its process), which frees the agent's slot for it. 409 when the
    session is not archived or a human started it (nothing is sent). Otherwise it always
    answers; ``kill`` says what happened on the machine (``sent``: a ``stop_session``
    action, ``action_id``, is on its way). Closing twice is harmless: an agent that no
    longer runs the session says so."""
    closed = await close_session(db, actor, session_id, settings)
    await db.commit()
    [summary] = await summarize(db, [closed.row], settings)
    return CloseResult(session=summary, kill=closed.kill, action_id=closed.action_id)


@router.post("/{session_id}/unarchive", response_model=SessionSummary)
async def unarchive(
    session_id: UrlText, db: Db, settings: SettingsDep, actor: HumanPrincipal
) -> SessionSummary:
    """Bring an archived session back to the live lists. Idempotent. A new event from
    the session does the same."""
    row = await unarchive_session(db, actor, session_id, settings)
    await db.commit()
    [summary] = await summarize(db, [row], settings)
    return summary
