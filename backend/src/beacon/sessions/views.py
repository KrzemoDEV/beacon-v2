"""The session response models shared by several routes, and how to build them."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from beacon.board.messages import ReplyBlocked
from beacon.domain.status import SessionStatus, TurnKind, WaitingFor, is_alerting, is_stale
from beacon.ingest.question import QuestionForm
from beacon.ingest.redaction import LIST_MESSAGE_LIMIT, cut
from beacon.models import AgentSession, Event

# What archiving did to the session on its machine: a stop or kill was sent to its agent,
# its machine is unknown or revoked, no agent is connected (or agents are off), it had
# ended already, nothing can end it (an agent without kill_session, no pane or pid), or
# the archive sweep left a session a human started running (only a person kills one).
KillOutcome = Literal[
    "sent", "not_found", "agent_offline", "already_ended", "unsupported", "skipped"
]


class SessionSummary(BaseModel):
    session_id: str
    machine: str
    tool: str
    project: str | None
    cwd: str | None
    status: SessionStatus
    last_message: str | None
    # The newest prompt or final answer, whichever came last (tool events never
    # count): what the monitor shows. Clipped like last_message in the list.
    last_turn_kind: TurnKind | None
    last_turn_message: str | None
    last_turn_at: datetime | None
    first_seen_at: datetime
    last_event_at: datetime
    last_event_received_at: datetime
    acked_at: datetime | None
    project_id: str | None
    git_remote: str | None
    git_branch: str | None
    git_head: str | None
    # Derived at read time, so the board and every other consumer agree.
    stale: bool
    alerting: bool
    # Started through a machine agent (PLAN-009), not by a human.
    started_by_beacon: bool
    # What a waiting session waits for, from its hooks (``domain.status.waiting_for``);
    # None for a session that is not waiting.
    waiting_for: WaitingFor | None
    # Whether a reply would be accepted now, and if not, why (the codes a refused
    # reply carries as well): one rule for the list, the live frames and the detail.
    can_reply: bool
    reply_blocked: ReplyBlocked | None
    # Archived sessions are left out of the live lists and counts; who archived
    # it is a user id, or "system" for the archive sweep.
    archived_at: datetime | None
    archived_by: str | None

    @classmethod
    def build(
        cls,
        row: AgentSession,
        now: datetime,
        stale_after: timedelta,
        *,
        started_by_beacon: bool,
        waiting_for: WaitingFor | None,
        reply_blocked: ReplyBlocked | None,
        full_message: bool = False,
    ) -> "SessionSummary":
        """``full_message`` keeps the whole last message and last turn message (the session
        page); by default they are clipped to ``LIST_MESSAGE_LIMIT``, because the list and its
        live updates carry every session on every refresh."""

        def clip(text: str | None) -> str | None:
            if text is None or full_message:
                return text
            return cut(text, LIST_MESSAGE_LIMIT)

        return cls(
            session_id=row.session_id,
            machine=row.machine,
            tool=row.tool,
            project=row.project,
            cwd=row.cwd,
            status=row.status,
            last_message=clip(row.last_message),
            last_turn_kind=row.last_turn_kind,
            last_turn_message=clip(row.last_turn_message),
            last_turn_at=row.last_turn_at,
            first_seen_at=row.first_seen_at,
            last_event_at=row.last_event_at,
            last_event_received_at=row.last_event_received_at,
            acked_at=row.acked_at,
            project_id=row.project_id,
            git_remote=row.git_remote,
            git_branch=row.git_branch,
            git_head=row.git_head,
            stale=is_stale(
                row.status, row.last_event_received_at, now, stale_after, row.tool_call_since
            ),
            alerting=is_alerting(
                row.status,
                row.last_event_received_at,
                row.acked_at,
                started_by_beacon=started_by_beacon,
            ),
            started_by_beacon=started_by_beacon,
            waiting_for=waiting_for,
            can_reply=reply_blocked is None,
            reply_blocked=reply_blocked,
            archived_at=row.archived_at,
            archived_by=row.archived_by,
        )


class EventSummary(BaseModel):
    """An event as the panel shows it. tmux captures and transcripts are left
    out: they can be large and the board has no use for them yet."""

    event_id: str
    hook_event_name: str | None
    status: SessionStatus
    message: str | None
    # One line of what the tool returned ("12 passed in 1.84s"), on PostToolUse and
    # PostToolUseFailure from machines that opted in; None otherwise. Untrusted text
    # from the machine: show it as text, never as markup.
    result: str | None
    event_at: datetime
    received_at: datetime
    # Only on a UserPromptSubmit that opens a turn: its 1-based number among all
    # the session's, so the panel can say "Turn 7" without having loaded turns
    # 1-6. None on the notice that a question was answered from the panel.
    turn_index: int | None

    @classmethod
    def build(cls, row: Event, turn_index: int | None = None) -> "EventSummary":
        return cls(
            event_id=row.event_id,
            hook_event_name=row.hook_event_name,
            status=row.status,
            message=row.message,
            result=row.result,
            event_at=row.event_at,
            received_at=row.received_at,
            turn_index=turn_index,
        )


class EventPage(BaseModel):
    """One page of a session's events, newest first. ``next_cursor`` is the
    ``before`` for the next (older) page, None on the last one."""

    events: list[EventSummary]
    next_cursor: str | None


class ArchiveResult(BaseModel):
    session: SessionSummary
    # None when the session was archived already (nothing was tried again).
    kill: KillOutcome | None
    action_id: str | None


class CloseResult(BaseModel):
    session: SessionSummary
    # What was done on the session's machine; never "skipped" or "already_ended".
    kill: KillOutcome
    action_id: str | None


class OpenQuestion(QuestionForm):
    """The form a waiting session asks (``ingest.question``). Untrusted text."""

    # The event that asked: a new question has a new id.
    event_id: str


class SessionDetail(SessionSummary):
    question: OpenQuestion | None
    recent_events: list[EventSummary]
    # True totals: ``recent_events`` is only the newest few.
    event_count: int
    turn_count: int
    # The tmux session of a session Beacon started in a terminal, for ``tmux attach`` on its
    # machine; None for a headless run or a session a person started.
    tmux_session: str | None
