"""A session's status: what its agent process is doing right now.

Plain Python, no FastAPI or SQLAlchemy imports, so the rules can be read and
tested on their own. Two things live here:

* the mapping from a Claude Code hook to a status, and
* the two flags derived from a session's timestamps: ``stale`` (the machine
  stopped reporting) and ``alerting`` (it needs you and you have not
  acknowledged it yet).

This status is *derived*, never chosen. A task's status ("how is the work
going", ``domain/tasks.py``) is a separate axis and must never be merged into
this one: the panel shows the two as separate badges.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Literal, get_args


class SessionStatus(StrEnum):
    # StrEnum members are real strings: SessionStatus.IDLE == "idle", and
    # they serialise to JSON and store in the database as plain text.
    # Open, and nothing finished yet: it has just started.
    IDLE = "idle"
    WORKING = "working"
    # The turn is over and the answer is there: the session is open and it is your turn.
    READY = "ready"
    WAITING = "waiting"
    ERROR = "error"
    DONE = "done"


# Claude Code hook name -> status. Beacon v1 trusted the status the reporter
# sent; v2 derives it here whenever it knows the hook, so a reporter with an
# old table (it still sends "idle" for a Stop) cannot put a session into the
# wrong state.
HOOK_STATUS: dict[str, SessionStatus] = {
    "SessionStart": SessionStatus.IDLE,
    "UserPromptSubmit": SessionStatus.WORKING,
    "PreToolUse": SessionStatus.WORKING,
    "PostToolUse": SessionStatus.WORKING,
    "PostToolUseFailure": SessionStatus.ERROR,
    "Notification": SessionStatus.WAITING,
    # Asking whether a tool may run: the session is blocked on a human.
    "PermissionRequest": SessionStatus.WAITING,
    "Stop": SessionStatus.READY,
    "StopFailure": SessionStatus.ERROR,
    "SessionEnd": SessionStatus.DONE,
}

# The two kinds of "turn" message a session shows as what it is doing: what the
# human asked (``prompt``) and what the agent answered when it stopped
# (``finished``). Any other hook (a tool call, a notification) is not a turn.
TurnKind = Literal["prompt", "finished"]
TURN_KINDS: tuple[str, ...] = get_args(TurnKind)

# Hook -> turn kind: the one definition of "which hooks are turns".
HOOK_TURN_KIND: dict[str, TurnKind] = {
    "UserPromptSubmit": "prompt",
    "Stop": "finished",
}

# Statuses worth interrupting a human for. `idle` and `working` are ambient, and so is
# `done`, except for a session Beacon started (``is_alerting``).
ALERT_STATUSES = frozenset({SessionStatus.READY, SessionStatus.WAITING, SessionStatus.ERROR})

# Statuses in which silence is normal: the session waits for a prompt, or is over.
QUIET_STATUSES = frozenset({SessionStatus.IDLE, SessionStatus.READY, SessionStatus.DONE})

# Statuses inside a turn; `error` is one too, unless the error ended the turn (TURN_FAILED_HOOK):
# the agent goes on after a failed tool call. Outside a turn, Claude Code's Notification only
# repeats "waiting for your input": it says nothing new, so it must not replace the status, the
# answer or the error. Only Claude Code: omp sends a Notification when it really waits (a form, a
# provider retry).
TURN_STATUSES = frozenset({SessionStatus.WORKING, SessionStatus.WAITING})
TURN_FAILED_HOOK: Final = "StopFailure"
REMINDER_HOOK: Final = "Notification"
REMINDER_TOOL: Final = "claude-code"

START_HOOK: Final = "SessionStart"
END_HOOK: Final = "SessionEnd"
# The source of the SessionStart that follows a compaction, which can run in the middle of a turn.
COMPACTION: Final = "compact"

# An answer to a Stop keeps the session going, unless it came too late for the CLI to use. With no
# event for this long after it, the session is taken to have stopped: it is your turn.
CONTINUES_WITHIN = timedelta(minutes=2)


def status_for(hook_event_name: str | None, reported: SessionStatus) -> SessionStatus:
    """The status an event puts its session in.

    A known hook decides; an unknown or missing one falls back to what the
    reporter said, so a newer reporter that learned a new hook still works.
    """
    if hook_event_name is None:
        return reported
    return HOOK_STATUS.get(hook_event_name, reported)


# How the notice begins that omp's extension sends when the operator answered the session's open
# question from the panel (``ASK_WAKE_TEXT`` in reporter/beacon-omp.ts). omp reports it like a
# prompt, but nobody asked for anything new: the turn that asked goes on.
ANSWER_NOTICE = "[Beacon] The operator answered your open question in the Beacon panel"
# ... and the notice that wakes an idle session for a reply (``WAKE_TEXT`` there and in
# reporter/beacon_wake.py).
WAKE_NOTICE = "[Beacon] The operator replied to this session in the Beacon panel"


def announces_reply(message: str | None) -> bool:
    """Whether a prompt is one of those two notices: it was sent for an operator's reply, and
    tells the session what to do if none follows."""
    return message is not None and message.startswith((ANSWER_NOTICE, WAKE_NOTICE))


def turn_kind_for(hook_event_name: str | None, message: str | None) -> TurnKind | None:
    """The turn kind an event carries, or None when it is not a turn."""
    if hook_event_name is None:
        return None
    kind = HOOK_TURN_KIND.get(hook_event_name)
    if kind == "prompt" and message is not None and message.startswith(ANSWER_NOTICE):
        return None
    return kind


# What a waiting session waits for: a decision on a tool call ("permission": answered in the
# session's own terminal) or the person's attention for something else ("input").
WaitingFor = Literal["permission", "input"]

# How many of a session's newest events decide ``waiting_for``. A permission prompt is one
# PermissionRequest and the notice that follows it: a few events, never a long run.
WAITING_LOOKBACK = 20


def waiting_for(status: SessionStatus, newest_hooks: Sequence[str | None]) -> WaitingFor | None:
    """What a session is waiting for, from the hooks it sent and nothing it wrote.

    ``newest_hooks`` are its newest events' hook names, newest first. A waiting session asks
    permission when a ``PermissionRequest`` is among them with only notices after it (its own
    ``Notification`` follows it), or when a tool call is its newest event: the call is on hold.
    Any other waiting session wants input. Message text never decides: a session could use the
    word "permission", or avoid it, to make a prompt look like something else. A session that is
    not waiting waits for nothing.
    """
    if status is not SessionStatus.WAITING:
        return None
    if newest_hooks and newest_hooks[0] == "PreToolUse":
        return "permission"
    for hook in newest_hooks:
        if hook == "PermissionRequest":
            return "permission"
        if hook != "Notification":
            break
    return "input"


# How long one tool call may run before a silent session counts as gone. A
# session whose newest event is a ``PreToolUse`` (a long test run, a build, a
# web fetch) sends nothing until the tool ends, so ``stale_after`` alone would
# call a working session dead. The cap bounds the benefit of the doubt: a
# crashed process never sends the closing event.
TOOL_CALL_MAX: Final = timedelta(hours=6)


def quiet_deadline(
    last_event_received_at: datetime,
    stale_after: timedelta,
    tool_call_since: datetime | None = None,
) -> datetime:
    """The moment a silent session turns stale: ``stale_after`` after its last
    event, or, while a tool call is in flight (``tool_call_since``: when its
    ``PreToolUse`` arrived, None once any other event followed), ``TOOL_CALL_MAX``
    after the call started, whichever is later. The one formula behind the
    ``stale`` flag, the lease's expiry and the lease sweep."""
    deadline = last_event_received_at + stale_after
    if tool_call_since is not None:
        deadline = max(deadline, tool_call_since + TOOL_CALL_MAX)
    return deadline


def is_stale(
    status: SessionStatus,
    last_event_received_at: datetime,
    now: datetime,
    stale_after: timedelta,
    tool_call_since: datetime | None = None,
) -> bool:
    """True when a session that should be reporting has not for longer than
    ``stale_after`` (longer than ``TOOL_CALL_MAX`` while it runs one tool call).

    Measured from Beacon's own receive time, not the event's timestamp, so a
    reporting machine with a wrong clock cannot make its sessions look fresh
    or dead. A session that waits for a prompt or has ended has nothing to report
    (``QUIET_STATUSES``), so it is never stale.
    """
    if status in QUIET_STATUSES:
        return False
    return now > quiet_deadline(last_event_received_at, stale_after, tool_call_since)


# A project may set its own staleness threshold within these bounds; the
# project API validates them and a CHECK constraint on projects repeats them.
MIN_STALE_AFTER_SECONDS: Final = 60
MAX_STALE_AFTER_SECONDS: Final = 7 * 24 * 60 * 60  # a week


def effective_stale_after(project_seconds: int | None, default: timedelta) -> timedelta:
    """The threshold for a project: its own setting, or the server default
    when it has none (``None``)."""
    if project_seconds is None:
        return default
    return timedelta(seconds=project_seconds)


@dataclass(frozen=True, slots=True)
class StaleThresholds:
    """The thresholds for a batch of sessions, loaded once for the batch.

    ``overrides`` maps a project id to its own setting in seconds; a project
    that is not in it, and a session without a project, use ``default``.
    """

    default: timedelta
    # default_factory: a fresh empty dict per instance, never one shared dict.
    overrides: Mapping[str, int] = field(default_factory=dict)

    def for_project(self, project_id: str | None) -> timedelta:
        if project_id is None:
            return self.default
        return effective_stale_after(self.overrides.get(project_id), self.default)


def is_alerting(
    status: SessionStatus,
    news_at: datetime,
    acked_at: datetime | None,
    *,
    started_by_beacon: bool,
) -> bool:
    """True when the session needs a human and nobody has acknowledged it.

    A ``done`` session counts only when Beacon started it: nobody sat at its
    terminal, so its result could pass unseen. One a human ran, a human closed.

    ``news_at`` is when the session last said something new. An acknowledgement
    silences it until then: a session you acked that works and waits again
    counts again, while a reminder, a resume or the end of a session that was
    not working is no news (``ingest.record``) and leaves the ack standing,
    whichever of the two is stored first.
    """
    if status not in ALERT_STATUSES and not (status is SessionStatus.DONE and started_by_beacon):
        return False
    return acked_at is None or acked_at < news_at
