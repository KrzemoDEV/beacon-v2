"""Record one hook event: the session upsert, the event row, the dedupe and the
seen-remote bookkeeping.

Beacon keeps only the sessions that belong to a project. An event of a session
that does not exist yet is stored only if its git remote belongs to a project;
otherwise it is dropped (``Dropped``): no session, no event. All that is kept
of it is the repository, in ``seen_remotes``, so the panel can offer it to a
project. A session that already exists keeps being updated, whether or not it
still belongs to a project.

The caller (``POST /events``) composes the hook's answer and commits.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Row, and_, case, exists, false, func, literal, not_, or_, select, true
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningInsert

from beacon import machines, project_repos
from beacon.auth.principals import Principal
from beacon.db import violated_constraint
from beacon.domain.remotes import normalize_remote
from beacon.domain.status import (
    COMPACTION,
    END_HOOK,
    REMINDER_HOOK,
    REMINDER_TOOL,
    START_HOOK,
    TURN_FAILED_HOOK,
    TURN_STATUSES,
    SessionStatus,
    status_for,
    turn_kind_for,
)
from beacon.errors import Conflict, Forbidden
from beacon.ingest.event import MAX_CLOCK_SKEW, IngestEvent, redacted
from beacon.models import AgentSession, Event, HookOutput, ProjectRepo

ANOTHER_MACHINE = "session belongs to another machine"


@dataclass(frozen=True, slots=True)
class Stored:
    """The event is new and stored; its session is up to date."""

    # The event as stored: its text already redacted.
    event: IngestEvent
    status: SessionStatus


@dataclass(frozen=True, slots=True)
class Duplicate:
    """This event_id was stored before (a retried POST). Everything this call
    wrote is rolled back; ``body`` is what the first POST was answered."""

    body: str | None


@dataclass(frozen=True, slots=True)
class Dropped:
    """The first event of a session that belongs to no project: not stored."""


type Recorded = Stored | Duplicate | Dropped


async def record_event(
    db: AsyncSession, principal: Principal, event: IngestEvent, now: datetime
) -> Recorded:
    """Store ``event`` (already authenticated as ``principal``) at receive time ``now``.

    Raises:
        Forbidden: the session belongs to another machine.
        Conflict: the event_id was stored for another session.
    """
    # A session belongs to the machine that first reported it. Without this
    # check, any machine could overwrite another machine's session status.
    await _check_owner(db, event)
    # From here on ``event`` holds only redacted text: nothing below can store
    # or announce what the hook sent as it was.
    event = redacted(event)
    new_status = status_for(event.hook_event_name, event.status)
    git_remote = normalize_remote(event.git_remote)
    claimed = await _claim_session(db, _upsert_session(event, new_status, git_remote, now))
    if claimed is None:
        # Nothing written: either another machine owns the session (it won a
        # race past the check above), or this is the first event of a session
        # that belongs to no project.
        await _check_owner(db, event)
        if git_remote is not None:
            await project_repos.record_seen_remote(db, git_remote, cwd=event.cwd, at=now)
        await _machine_reported(db, principal, event, now)
        return Dropped()
    if claimed.project_id is None and git_remote is not None:
        # An existing session that belongs to no project (its repo was removed
        # from the project, or the project deleted) still reports from a repo
        # worth offering. Before the event is stored, so a retried POST rolls
        # this back with the rest and counts once.
        await project_repos.record_seen_remote(db, git_remote, cwd=event.cwd, at=now)
    if not await _insert_event(db, event, new_status, now):
        return await _replay(db, event)
    await _machine_reported(db, principal, event, now)
    return Stored(event=event, status=new_status)


async def _check_owner(db: AsyncSession, event: IngestEvent) -> None:
    owner = await db.scalar(
        select(AgentSession.machine).where(AgentSession.session_id == event.session_id)
    )
    if owner is not None and owner != event.machine:
        raise Forbidden(ANOTHER_MACHINE)


def _upsert_session(
    event: IngestEvent, new_status: SessionStatus, git_remote: str | None, now: datetime
) -> ReturningInsert[str, str | None]:
    """The one statement that creates the session or brings it up to date.

    An event that is *older* than what the session already shows (a late
    retry) leaves the session's state alone, but still counts as a sign of
    life; the event is stored either way.
    """
    # Resolved inside the upsert statement (a scalar subquery), not in a
    # separate one: a repo added or removed in between cannot leave the
    # session in the wrong project.
    project_id: Any = (
        select(ProjectRepo.project_id)
        .where(ProjectRepo.remote_url_normalized == git_remote)
        .scalar_subquery()
        if git_remote is not None
        else literal(None, AgentSession.project_id.type)
    )
    # The clamp keeps a clock running ahead from pinning the session's order.
    event_at = min(event.timestamp, now + MAX_CLOCK_SKEW)
    # A prompt or a final answer with something to say is the session's newest
    # "turn"; every other event (a tool call, a notification) is not.
    turn_kind = turn_kind_for(event.hook_event_name, event.message)
    is_turn = turn_kind is not None and bool(event.message and event.message.strip())
    session_values: dict[str, Any] = {
        "session_id": event.session_id,
        "machine": event.machine,
        "tool": event.tool,
        "project": event.project,
        "cwd": event.cwd,
        "status": new_status,
        "last_message": event.message,
        "first_seen_at": now,
        "last_event_at": event_at,
        "last_event_received_at": now,
        "news_at": now,
        "continued_at": None,
        "turn_failed": event.hook_event_name == TURN_FAILED_HOOK,
        "git_remote": git_remote,
        "git_branch": event.git_branch,
        "git_head": event.git_head,
        "tool_call_since": now if event.hook_event_name == "PreToolUse" else None,
        "pid": event.pid,
        "tmux_target": event.tmux.target if event.tmux is not None else None,
    }
    if is_turn:
        session_values["last_turn_kind"] = turn_kind
        session_values["last_turn_message"] = event.message
        session_values["last_turn_at"] = event_at
    # INSERT ... SELECT, not INSERT ... VALUES, to create a session only if it
    # belongs to a project. The SELECT has no FROM: it is one row of values
    # that exists only if the repo belongs to a project or the session already
    # does. A check in Python first ("is it linked? then insert") would race
    # with a repo added or removed in between; here the decision and the write
    # are one statement on one snapshot, like the project lookup above.
    # No row means nothing is inserted and ON CONFLICT is not reached, which is
    # why an existing session must make the SELECT yield its row too.
    columns = AgentSession.__table__.c
    one_row = select(
        *(literal(value, columns[name].type).label(name) for name, value in session_values.items()),
        project_id.label("project_id"),
    )
    session_exists = exists().where(AgentSession.session_id == event.session_id)
    if git_remote is not None:
        one_row = one_row.where(
            or_(exists().where(ProjectRepo.remote_url_normalized == git_remote), session_exists)
        )
    else:
        one_row = one_row.where(session_exists)
    upsert = insert(AgentSession).from_select([*session_values, "project_id"], one_row)
    return upsert.on_conflict_do_update(
        index_elements=[AgentSession.session_id],
        set_=_update_columns(upsert, event, is_turn=is_turn, has_remote=git_remote is not None),
        # Only the machine that owns the session: the owner check is a
        # separate statement, so two machines posting the first event of one
        # session can race past it.
        where=AgentSession.machine == upsert.excluded.machine,
    ).returning(AgentSession.session_id, AgentSession.project_id)


def _update_columns(
    upsert: Insert, event: IngestEvent, *, is_turn: bool, has_remote: bool
) -> dict[str, Any]:
    """What an existing session takes from the event."""
    excluded = upsert.excluded  # Postgres's name for the row we tried to insert
    newer = AgentSession.last_event_at <= excluded.last_event_at

    # Each column takes the new value only if this event is not older than
    # what the session already shows; otherwise it keeps the current one.
    def if_newer(new: Any, current: Any) -> Any:
        return case((newer, new), else_=current)

    set_: dict[str, Any] = {
        column: if_newer(excluded[column], getattr(AgentSession, column))
        for column in (
            "project",
            "cwd",
            "status",
            "last_message",
            "last_event_at",
            "tool_call_since",  # replaced even by NULL: any later event ends the call
            "continued_at",  # likewise: any later event shows what became of the session
            "turn_failed",
        )
    }
    # Whether the event says something new, which an acknowledgement given before does not cover.
    says_something: Any = true()
    hook = event.hook_event_name
    is_reminder = hook == REMINDER_HOOK and event.tool == REMINDER_TOOL
    tool_failed = and_(
        AgentSession.status == SessionStatus.ERROR, AgentSession.turn_failed.is_(False)
    )
    # A turn whose Stop Beacon answered is over if a reminder is the next thing that comes.
    in_turn = and_(
        or_(AgentSession.status.in_(TURN_STATUSES), tool_failed),
        or_(AgentSession.continued_at.is_(None), not_(newer)),
    )
    if hook == START_HOOK and event.session_source == COMPACTION:
        # The session goes on with what it was doing, or waits as it did. (After an answered
        # Stop it shows that the session went on, like any other event.)
        for column in ("status", "last_message", "tool_call_since", "turn_failed"):
            set_[column] = getattr(AgentSession, column)
        says_something = false()
    elif is_reminder:
        set_["status"] = case(
            (in_turn, set_["status"]),
            (
                AgentSession.status.in_(TURN_STATUSES),
                literal(SessionStatus.READY, AgentSession.status.type),
            ),
            else_=AgentSession.status,
        )
        for column in ("last_message", "turn_failed"):
            set_[column] = case((in_turn, set_[column]), else_=getattr(AgentSession, column))
        says_something = in_turn
    elif hook == START_HOOK:
        says_something = false()
    elif hook == END_HOOK:
        # Ended in the middle of its work: that is news. Else its last word still stands.
        says_something = or_(AgentSession.status == SessionStatus.WORKING, tool_failed)
    set_["news_at"] = case(
        (and_(newer, says_something), func.greatest(AgentSession.news_at, excluded.news_at)),
        else_=AgentSession.news_at,
    )
    # The turn columns move together, and only for a turn event that is not
    # older than the stored turn (a session with no turn yet takes it). Any
    # other event leaves them alone.
    if is_turn:
        turn_is_newer = or_(
            AgentSession.last_turn_at.is_(None),
            AgentSession.last_turn_at <= excluded.last_turn_at,
        )
        for column in ("last_turn_kind", "last_turn_message", "last_turn_at"):
            set_[column] = case(
                (turn_is_newer, excluded[column]), else_=getattr(AgentSession, column)
            )
    # Liveness runs on receive time, whatever the event says about itself:
    # staleness and lease sweeps must not depend on a machine's clock.
    set_["last_event_received_at"] = func.greatest(
        AgentSession.last_event_received_at, excluded.last_event_received_at
    )
    # Git fields: an event without git info (an older reporter, a hook that
    # skipped the lookup) keeps what the session already has.
    for column in ("git_remote", "git_branch", "git_head"):
        current = getattr(AgentSession, column)
        set_[column] = if_newer(func.coalesce(excluded[column], current), current)
    # Where the session runs: an event that does not say keeps what is known.
    for column in ("pid", "tmux_target"):
        current = getattr(AgentSession, column)
        set_[column] = if_newer(func.coalesce(excluded[column], current), current)
    # A session that is alive again comes back from the archive: only for an event that is
    # newer than what the session shows, received after the archive, and not an ending
    # (the SessionEnd that archiving's own kill makes must not bring it back) nor a reminder.
    comes_back = and_(
        AgentSession.archived_at.is_not(None),
        newer,
        in_turn if is_reminder else true(),
        AgentSession.archived_at < excluded.last_event_received_at,
        excluded.status != SessionStatus.DONE,
    )
    for column in ("archived_at", "archived_by"):
        set_[column] = case((comes_back, None), else_=getattr(AgentSession, column))
    # The project follows the remote: re-resolved whenever a remote is sent.
    set_["project_id"] = (
        if_newer(excluded.project_id, AgentSession.project_id)
        if has_remote
        else AgentSession.project_id
    )
    return set_


async def _claim_session(
    db: AsyncSession, upsert_session: ReturningInsert[str, str | None]
) -> Row[str, str | None] | None:
    """Run the upsert; its row (session id, project id), or None when nothing was written."""
    try:
        # A savepoint, so the one refusal below leaves the transaction usable.
        async with db.begin_nested():
            return (await db.execute(upsert_session)).one_or_none()
    except IntegrityError as err:
        if violated_constraint(err) != "fk_sessions_project_id_projects":
            raise
        # The project was deleted while this statement waited for the
        # session row (or the table) the delete had locked: the project it
        # read from the repo, before the wait, is gone. Once more, as a new
        # statement: it sees the repo gone with its project.
        return (await db.execute(upsert_session)).one_or_none()


async def _insert_event(
    db: AsyncSession, event: IngestEvent, new_status: SessionStatus, now: datetime
) -> bool:
    """Store the event; False when this event_id was stored before (a retried
    POST). RETURNING gives back the id only if a row was really inserted."""
    inserted = await db.scalar(
        insert(Event)
        .values(
            event_id=event.event_id,
            session_id=event.session_id,
            machine=event.machine,
            tool=event.tool,
            hook_event_name=event.hook_event_name,
            status=new_status,
            message=event.message,
            question_form=event.question_form.model_dump() if event.question_form else None,
            permission_mode=event.permission_mode,
            event_at=event.timestamp,
            received_at=now,
            tmux=event.tmux.model_dump() if event.tmux else None,
            transcript=[turn.model_dump() for turn in event.transcript]
            if event.transcript
            else None,
            result=event.result,
        )
        .on_conflict_do_nothing(index_elements=[Event.event_id])
        .returning(Event.event_id)
    )
    return inserted is not None


async def _replay(db: AsyncSession, event: IngestEvent) -> Duplicate:
    """Undo this call's writes, so a retry changes nothing, and replay what the
    first POST was answered: a retry must never run the contributors again (a
    directive would be claimed twice)."""
    await db.rollback()
    # Only the same session on the same machine may replay: an event_id
    # reused by someone else must not leak the stored answer.
    stored_event = (
        await db.execute(
            select(Event.session_id, Event.machine, HookOutput.body)
            .outerjoin(HookOutput, HookOutput.event_id == Event.event_id)
            .where(Event.event_id == event.event_id)
        )
    ).one()
    if (stored_event.session_id, stored_event.machine) != (event.session_id, event.machine):
        raise Conflict("event_id already used by another session")
    return Duplicate(body=stored_event.body)


async def _machine_reported(
    db: AsyncSession, principal: Principal, event: IngestEvent, now: datetime
) -> None:
    """An enrolled machine is alive, and runs what ``event`` says, if it says.
    A machine on the shared secret has no row: nothing to record."""
    if principal.machine_id is not None:
        await machines.touch(db, principal.machine_id, now)
        await machines.record_platform(db, principal.machine_id, event.os, event.arch)
