"""The closed vocabularies of a summary (docs/summaries.md).

Here, not in ``beacon/tldr``, because the database's CHECK constraints are
built from these names and the models never import a service package.
"""

from enum import StrEnum
from typing import Final


class TldrKind(StrEnum):
    """What a summary is of. Its ``ref`` names the one text of that kind."""

    TASK = "task"  # brief, acceptance criteria and result; ref: the task's id
    SPEC = "spec"  # an execution spec; ref: the spec's id
    REVIEW = "review"  # a pull request's brief and open findings; ref: the pull request's id
    LEDGER_ENTRY = "ledger_entry"  # ref: "<project slug>/<entry id>"
    SESSION_ANSWER = "session_answer"  # what a session said; ref: the event's id
    CHAT_ANSWER = "chat_answer"  # an answer of the orchestrator; ref: the message's id
    ADR_DRAFT = "adr_draft"  # ref: the draft's number


class TldrStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


OPEN_TLDR_STATUSES: Final = (TldrStatus.QUEUED.value, TldrStatus.RUNNING.value)
