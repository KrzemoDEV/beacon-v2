"""The closed vocabularies of a chat turn: how it stands, and what it says.

Here, not in ``beacon/ai``, because the database's CHECK constraints are built
from these names and the models never import the AI package.
"""

from enum import StrEnum


class TurnStatus(StrEnum):
    QUEUED = "queued"  # waits for a free slot (or for the conversation's running turn)
    RUNNING = "running"  # a worker holds its lease
    DONE = "done"  # the model answered
    ERROR = "error"  # the model or Beacon failed, or the turn ran out of time
    INTERRUPTED = "interrupted"  # its worker stopped or died; never run again
    CANCELLED = "cancelled"  # the operator stopped it


OPEN_TURN_STATUSES = (TurnStatus.QUEUED, TurnStatus.RUNNING)

# What a turn reports while it runs (``ai.loop.TurnEvent.kind``), and the
# names of its Server-Sent Events.
TURN_EVENT_KINDS = ("status", "delta", "tool_call", "tool_result", "proposal", "done", "error")
