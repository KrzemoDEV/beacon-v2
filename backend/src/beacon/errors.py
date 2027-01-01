"""Domain errors: what a service says when it refuses.

Services (projects, and later the board) raise these instead of
``HTTPException``, so the same rule can be called from an HTTP route, the
worker, or a chat action without knowing about HTTP. One exception handler
in ``main.py`` turns them into responses; ``status_code`` says which.

A refusal the panel must tell apart from the others without reading the
message carries a ``code`` too (see ``ErrorCode``).
"""

from typing import Literal

from pydantic import ValidationError

# Every machine-readable refusal code, lower snake_case and stable: the panel
# switches on these, so never rename one. A new code is added here, with a
# one-line comment, before it is raised.
ErrorCode = Literal[
    # Session replies
    "directives_off",  # replies to sessions are switched off on this server
    "tool_unsupported",  # Beacon cannot send text to this session's tool
    "too_many_pending",  # the session already has the most replies it may have waiting
    "secret_detected",  # the text looks like it holds a secret
    "reply_not_pending",  # the reply was delivered, cancelled or expired already
    # Code review
    "github_off",  # the GitHub link is off, so no pull request can be read or reviewed
    "repository_unknown",  # Beacon does not know which repository the pull request is in
    "head_moved",  # the pull request has other commits than the ones the operator saw
    "base_moved",  # the pull request goes into another branch than the one the operator saw
    "agents_off",  # no machine can run a review: agents are off, or on no machine
    "run_open",  # a review of this pull request is already queued or running
    "open_findings",  # a finished review of these changes has a high finding still open
    "findings_changed",  # a finding to send is dismissed, or of other changes
    "submit_in_flight",  # a review of this pull request is being submitted right now
    "pull_request_merged",  # the pull request is merged: nothing is left to review
    "pull_request_closed",  # the pull request is closed: it is reviewed once it is open again
    "not_mergeable",  # the pull request cannot be merged from Beacon now
    # Ledger
    "already_decided",  # the proposal already has a verdict
    "entry_retracted",  # the entry was retracted
    "project_archived",  # the project is archived and takes no changes
    # Knowledge base
    "kb_off",  # the KB link is off
    "kb_writes_off",  # the KB is read-only (no write URL)
    "wrong_write_state",  # the Beacon page is not in a state this action applies to
    "kb_no_path",  # the project has no KB path, so it has no pages in the KB
    # Projects
    "repo_taken",  # the repository already belongs to another project
    "project_busy",  # a project create or delete waited too long for a lock: try again
    "project_has_open_tasks",  # the project has unfinished tasks, so it cannot be deleted
    # Chat proposals
    "proposal_expired",  # the proposal passed its time before it was answered
    "proposal_not_pending",  # the proposal was approved, rejected or run already
    # Tasks
    "criteria_changed",  # the acceptance criterion's text changed since the panel read it
    "task_held",  # a session holds the task: release or cancel it before deleting it
    "task_has_dependents",  # another task depends on this one, so it cannot be deleted
    # Execution specs
    "ai_off",  # no AI endpoint is set up, so nothing can be generated
    "unknown_model",  # the model named is not one of the offered models
    "spec_generating",  # a spec of this task is already being generated
    "spec_edited",  # the current spec holds the owner's edits; replace_edits was not given
    "spec_not_editable",  # the spec is not generated, or not the task's current one
    "spec_not_attachable",  # the draft is not done, expired, of another project or creator
    "spec_rate_limited",  # the operator asked for more spec generations an hour than allowed
    # ADR drafts (decision #47)
    "adr_generating",  # a draft of this ADR is already being generated
    "adr_edited",  # the current draft holds the operator's edits; replace_edits was not given
    "adr_not_draftable",  # the ADR request is past drafting (pending, created, failed)
    "adr_not_editable",  # the ADR request holds no draft to edit
    "adr_not_publishable",  # the ADR request has nothing to publish in its state
    "adr_rate_limited",  # more ADR draft generations an hour than allowed
    # Summaries of long texts
    "tldr_rate_limited",  # more summaries an hour than allowed
]


class DomainError(Exception):
    status_code = 400

    def __init__(self, message: str, *, code: ErrorCode | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class Invalid(DomainError):
    status_code = 400


class Forbidden(DomainError):
    status_code = 403


class NotFound(DomainError):
    status_code = 404


class Conflict(DomainError):
    status_code = 409


class Unprocessable(DomainError):
    """Well-formed but refused content (a secret in a ledger entry)."""

    status_code = 422


class TooManyRequests(DomainError):
    status_code = 429


class BadGateway(DomainError):
    """A service Beacon depends on (the knowledge base) failed."""

    status_code = 502


class ToolRefused(Exception):
    """A tool refuses the call: an MCP tool, or one of the chat's read tools.

    The caller reads the message: an agent gets it as a tool error (and the
    audit row says ``denied``), the model as a result it can correct itself
    from. ``code`` is ``DomainError``'s, kept so a caller can tell refusals
    apart without reading the message."""

    def __init__(self, message: str, *, code: ErrorCode | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    @classmethod
    def of(cls, exc: DomainError) -> "ToolRefused":
        """A service's refusal as a tool's, keeping its code."""
        return cls(exc.message, code=exc.code)


def validation_summary(exc: ValidationError, root: str, *, limit: int | None = None) -> str:
    """Pydantic's complaints in one line (``"field.part: message; ..."``), for
    a caller to correct itself. ``root`` names a complaint about the whole
    value; ``limit`` keeps only the first ones."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or root}: {error['msg']}"
        for error in exc.errors()[:limit]
    )
