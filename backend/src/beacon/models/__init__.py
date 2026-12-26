"""ORM models: the tables Beacon stores, one module per aggregate.

``from beacon.models import Task`` works for every model and constant: this
package imports each module (which also registers its tables on ``Base``).

Every change here needs an Alembic migration in ``migrations/versions/``.
The migration, not this file, is what creates the tables; the test
``test_models_match_migrations`` fails if the two drift apart.
"""

from beacon.models.agents import (
    AGENT_ACTION_KINDS,
    AGENT_ACTION_STATES,
    AgentAction,
    AgentConnection,
)
from beacon.models.base import (
    ACTOR_KINDS,
    ACTOR_KINDS_SQL,
    AUDIT_DETAIL_MAX,
    AUDIT_OUTCOMES,
    ActorKind,
    AuditOutcome,
    Timestamp,
)
from beacon.models.board import (
    Assignment,
    Directive,
    ExecutionSpec,
    Task,
    TaskStart,
    ToolGrant,
)
from beacon.models.chat import (
    ACTION_NAMES,
    FLOOR_NAMES,
    ActionPolicy,
    AiRole,
    ChatMessage,
    ChatTurn,
    ChatTurnEvent,
    Conversation,
    Proposal,
)
from beacon.models.kb import (
    KB_ADR_STATES,
    KB_CONFLICT_REASONS,
    KB_PAGE_KINDS,
    KB_WRITE_KINDS,
    KB_WRITE_STATES,
    KbAdrDraft,
    KbAdrRequest,
    KbPage,
    KbSyncState,
    KbWrite,
)
from beacon.models.ledger import (
    LEDGER_CONFIDENCES,
    LEDGER_SEARCH_SQL,
    LEDGER_STATUSES,
    LEDGER_TRUSTS,
    LEDGER_TYPES,
    LEDGER_VISIBILITIES,
    EphemeralEntry,
    LedgerCounter,
    LedgerCurrent,
    LedgerCursor,
    LedgerEntry,
    LedgerQuarantine,
    LedgerRetracted,
)
from beacon.models.projects import (
    Project,
    ProjectRepo,
    SeenRemote,
)
from beacon.models.retrieval import (
    EMBED_DIMENSIONS,
    EMBED_SOURCE_KINDS,
    EMBED_TSV_SQL,
    EmbedCursor,
    Embedding,
)
from beacon.models.reviews import (
    CodeReview,
    GitHubRepo,
    Pull,
    ReviewComment,
    ReviewRun,
)
from beacon.models.sessions import (
    AgentSession,
    Enrollment,
    Event,
    Machine,
)
from beacon.models.system import (
    AuditEntry,
    HookOutput,
    Job,
    RevokedLogin,
    WorkerHeartbeat,
)

__all__ = [
    "ACTION_NAMES",
    "ACTOR_KINDS",
    "ACTOR_KINDS_SQL",
    "AGENT_ACTION_KINDS",
    "AGENT_ACTION_STATES",
    "AUDIT_DETAIL_MAX",
    "AUDIT_OUTCOMES",
    "ActionPolicy",
    "AiRole",
    "ActorKind",
    "AgentAction",
    "AgentConnection",
    "AgentSession",
    "Assignment",
    "AuditEntry",
    "AuditOutcome",
    "ChatMessage",
    "ChatTurn",
    "ChatTurnEvent",
    "CodeReview",
    "Conversation",
    "Directive",
    "EMBED_DIMENSIONS",
    "EMBED_SOURCE_KINDS",
    "EMBED_TSV_SQL",
    "EmbedCursor",
    "Embedding",
    "Enrollment",
    "EphemeralEntry",
    "Event",
    "ExecutionSpec",
    "FLOOR_NAMES",
    "GitHubRepo",
    "HookOutput",
    "Job",
    "KB_ADR_STATES",
    "KB_CONFLICT_REASONS",
    "KB_PAGE_KINDS",
    "KB_WRITE_KINDS",
    "KB_WRITE_STATES",
    "KbAdrDraft",
    "KbAdrRequest",
    "KbPage",
    "KbSyncState",
    "KbWrite",
    "LEDGER_CONFIDENCES",
    "LEDGER_SEARCH_SQL",
    "LEDGER_STATUSES",
    "LEDGER_TRUSTS",
    "LEDGER_TYPES",
    "LEDGER_VISIBILITIES",
    "LedgerCounter",
    "LedgerCurrent",
    "LedgerCursor",
    "LedgerEntry",
    "LedgerQuarantine",
    "LedgerRetracted",
    "Machine",
    "Project",
    "ProjectRepo",
    "Proposal",
    "Pull",
    "ReviewComment",
    "ReviewRun",
    "RevokedLogin",
    "SeenRemote",
    "Task",
    "TaskStart",
    "Timestamp",
    "ToolGrant",
    "WorkerHeartbeat",
]
