"""The ``POST /events`` body as Beacon reads it, and its redaction.

The body is Beacon v1's (ADR-008) unchanged. Every field is bounded and
cleaned at parse time (``IngestEvent``); credential-shaped text in the
message, transcript and tmux capture is replaced by the secret scanner's
marker before anything is stored or announced (``redacted``), and a step
result in which the scanner finds anything is dropped instead. The event
itself is always kept.
"""

import re
from datetime import timedelta
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    Field,
    WrapValidator,
    model_validator,
)

from beacon import machines
from beacon.domain.remotes import MAX_LENGTH
from beacon.domain.status import SessionStatus
from beacon.ingest.question import QuestionForm, redact_form, whole_or_none
from beacon.ingest.redaction import (
    CAPTURE_LIMIT,
    MESSAGE_LIMIT,
    RESULT_LIMIT,
    TURN_LIMIT,
    cut,
    one_line,
    optional_line,
    redact_text,
    scrub_result,
    single_line,
)


def _truncate(limit: int) -> AfterValidator:
    # Truncate rather than reject: the reporter swallows every error so it
    # never breaks a hook, so a 422 would lose the event silently. `cut` ends
    # the text in "…", the same mark the reporter leaves.
    return AfterValidator(lambda text: cut(text, limit) if text is not None else None)


Message = Annotated[str | None, _truncate(MESSAGE_LIMIT)]
# One plain line (no line breaks, control or bidi characters), cut to RESULT_LIMIT.
Result = Annotated[str | None, AfterValidator(lambda text: one_line(text, RESULT_LIMIT))]
# The hooks that carry a step result: what a tool returned. On any other hook a result is
# dropped (the event is kept), so the field cannot become a second message.
RESULT_HOOKS = frozenset({"PostToolUse", "PostToolUseFailure"})


def _exact_identifier(text: str) -> str:
    if single_line(text) != text:
        raise ValueError("must be one line without control, invisible or surrounding space")
    return text


def _exact_or_none(text: str | None) -> str | None:
    return text if text is not None and single_line(text) == text else None


# The short fields the panel shows, some with a Copy button meant for a terminal, must never
# hold a line break: "/srv/app\ncurl ... | sh" would paste as a second command. Two rules:
#
# - A field Beacon decides with (an identifier the token, the owner check and the retry
#   check match; the hook; the tool a grant is matched against; the folder a session is
#   started in; the remote that picks the project) must already be one plain line
#   (`single_line` leaves it unchanged). Cleaning it could turn a value that matches nothing
#   into one that matches ("Bash " into "Bash"), so it is never cleaned: an identifier is
#   refused (no event without one), any other field counts as not sent.
# - A field that is only shown is cleaned: each run of control, format or other invisible
#   characters becomes one space. Printable text, a path with spaces or accents, is kept.
ExactIdentifier = AfterValidator(_exact_identifier)
Exact = AfterValidator(_exact_or_none)
Line = AfterValidator(optional_line)
# What `git rev-parse` prints for a commit: 7 to 40 hex digits. Anything else is no commit.
COMMIT_HASH = re.compile(r"[0-9a-fA-F]{7,40}")


def _commit_hash(text: str | None) -> str | None:
    return text if text is not None and COMMIT_HASH.fullmatch(text) else None


class TmuxCapture(BaseModel):
    target: Annotated[str, Field(max_length=200), AfterValidator(single_line)]
    capture: Annotated[str, _truncate(CAPTURE_LIMIT)]


class TranscriptTurn(BaseModel):
    role: Annotated[str, Field(max_length=32), AfterValidator(single_line)]
    text: str = Field(max_length=TURN_LIMIT)


# A machine's clock may be wrong. An event dated further ahead than this is
# treated as dated this far ahead, so one bad timestamp cannot make every later
# event look "older" for hours.
MAX_CLOCK_SKEW = timedelta(minutes=5)


def _without_nul(value: Any) -> Any:
    """``value`` with NUL characters removed from every string inside it."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {key: _without_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    return value


def _plausible_pid(value: Any) -> int | None:
    """A process id, or None (a hook is never refused over it)."""
    if type(value) is int and 1 < value < 2**31:
        return value
    return None


def _drop_long_remote(url: str | None) -> str | None:
    return url if url is not None and len(url) <= MAX_LENGTH else None


class IngestEvent(BaseModel):
    """The ``POST /events`` body. Unknown fields are ignored (Pydantic's
    default), so a newer reporter sending extra fields still works."""

    # Postgres refuses NUL in text, and the reporter swallows errors, so a 500
    # would drop the event silently: strip the character instead.
    @model_validator(mode="before")
    @classmethod
    def _strip_nul(cls, data: Any) -> Any:
        return _without_nul(data)

    event_id: Annotated[str, Field(min_length=1, max_length=200), ExactIdentifier]
    machine: Annotated[str, Field(min_length=1, max_length=200), ExactIdentifier]
    tool: Annotated[str, Field(min_length=1, max_length=64), ExactIdentifier]
    session_id: Annotated[str, Field(min_length=1, max_length=200), ExactIdentifier]
    project: Annotated[str | None, Field(max_length=500), Line] = None
    # The folder `start_session` starts a session in: matched, so exact.
    cwd: Annotated[str | None, Field(max_length=4096), Exact] = None
    hook_event_name: Annotated[str | None, Field(max_length=64), Exact] = None
    # Sent only with PermissionRequest; matched exactly against a tool grant.
    tool_name: Annotated[str | None, Field(max_length=200), Exact] = None
    status: SessionStatus
    message: Message = None
    # The `ask` form a Notification waits on (omp). Kept whole or not at all.
    question_form: Annotated[QuestionForm | None, WrapValidator(whole_or_none)] = None
    permission_mode: Annotated[str | None, Field(max_length=64), Line] = None
    # AwareDatetime: a timestamp without a timezone is rejected instead of
    # being silently read as local time.
    timestamp: AwareDatetime
    tmux: TmuxCapture | None = None
    transcript: list[TranscriptTurn] | None = Field(default=None, max_length=40)
    # Git context (v2 reporters). The remote may carry credentials; only its
    # normalised form is ever stored.
    # An over-long remote cannot be truncated (a prefix could normalise into
    # a different, valid repo), so it counts as "no remote".
    git_remote: Annotated[str | None, AfterValidator(_drop_long_remote), Exact] = None
    git_branch: Annotated[str | None, Field(max_length=255), Line] = None
    # Not refused when it is no commit hash (a hook must never fail): stored as unknown.
    git_head: Annotated[str | None, AfterValidator(_commit_hash)] = None
    # Claude Code's Stop input: true when this Stop follows a Stop hook that
    # already kept the session going. Hook-output contributors use it to
    # avoid loops.
    stop_hook_active: bool = False
    # One line of what the tool returned, from machines that opted in
    # (BEACON_TOOL_RESULTS=1). Untrusted: see `redacted`.
    result: Result = None
    # Why a SessionStart fired, as Claude Code says it (startup, resume, clear, compact).
    session_source: Annotated[str | None, Field(max_length=64), Exact] = None
    # What the machine runs, sent with SessionStart; stored only for an
    # enrolled machine (see `machines.record_platform`).
    os: machines.OsText = None
    arch: machines.ArchText = None
    # The agent process (claude, omp) the hook ran for: where the machine agent's
    # kill_session aims for a session a human started. An implausible one is dropped.
    pid: Annotated[int | None, BeforeValidator(_plausible_pid)] = None


def redacted(event: IngestEvent) -> IngestEvent:
    """``event`` with credential-shaped text in its message, question form,
    transcript and tmux capture replaced by the scanner's marker, without its
    result if the scanner finds anything in that or the event is not a tool's
    outcome, and without a question form unless it is a ``Notification``.

    Every input is bounded (a message of 8000 characters, at most 40 turns
    of 4000, a capture of 4000, a result of 300) and the scanner is linear,
    so this costs a bounded amount of work per event. It never raises: a hook
    event is kept, never refused.
    """
    message = redact_text(event.message, MESSAGE_LIMIT) if event.message is not None else None
    transcript = (
        [
            turn.model_copy(update={"text": redact_text(turn.text, TURN_LIMIT)})
            for turn in event.transcript
        ]
        if event.transcript is not None
        else None
    )
    tmux = (
        event.tmux.model_copy(update={"capture": redact_text(event.tmux.capture, CAPTURE_LIMIT)})
        if event.tmux is not None
        else None
    )
    result = (
        scrub_result(event.result)
        if event.result is not None and event.hook_event_name in RESULT_HOOKS
        else None
    )
    question_form = (
        redact_form(event.question_form)
        if event.question_form is not None and event.hook_event_name == "Notification"
        else None
    )
    return event.model_copy(
        update={
            "message": message,
            "question_form": question_form,
            "transcript": transcript,
            "tmux": tmux,
            "result": result,
        }
    )
