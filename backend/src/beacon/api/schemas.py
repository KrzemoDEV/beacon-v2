"""Count models shared by the sessions, machines and projects routes.

They stay in this module because the OpenAPI schema names them after it
(``beacon__api__schemas__StatusCounts``: the tasks route has its own
``StatusCounts``), and the panel's generated types use that name.
"""

from collections.abc import Mapping
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from beacon.domain.status import SessionStatus


class StatusCounts(BaseModel):
    """A count per session status. A field per status, so the panel reads
    ``by_status.waiting`` without a lookup that can miss."""

    # forbid: a new SessionStatus fails loudly here instead of vanishing from the counts.
    model_config = ConfigDict(extra="forbid")

    working: int
    ready: int
    idle: int
    waiting: int
    error: int
    done: int

    @classmethod
    def build(cls, counts: Mapping[SessionStatus, int]) -> "StatusCounts":
        return cls(**{status.value: counts.get(status, 0) for status in SessionStatus})


class ProjectSessionStats(BaseModel):
    project_id: str
    by_status: StatusCounts
    stale: int


class MachineSessionStats(BaseModel):
    """One machine's share of ``SessionStats``: what the board shows when filtered to it."""

    machine: str
    by_status: StatusCounts
    stale: int
    alerting: int
    oldest_alert_at: datetime | None


class SessionStats(BaseModel):
    """True counts over every linked session, not just the newest page of the list.

    ``alerting`` counts what the list flags ``alerting`` (a finished turn
    counts until acknowledged); ``oldest_alert_at`` is the earliest
    ``last_event_received_at`` among them."""

    by_status: StatusCounts
    stale: int
    alerting: int
    oldest_alert_at: datetime | None
    by_project: list[ProjectSessionStats]
    # Sorted by machine name; the sessions of a machine that has none linked are not listed.
    by_machine: list[MachineSessionStats]
