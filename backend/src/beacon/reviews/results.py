"""What a machine reports about a run (docs/agent.md#code-reviews).

Everything in it is untrusted: a model wrote it over untrusted code, on a
machine. It is validated and bounded here, stored as text and shown as text.
"""

from collections import Counter
from typing import Annotated, Final, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal
from beacon.config import Settings
from beacon.domain.reviews import FindingState, RunStatus, Severity
from beacon.errors import Conflict, Forbidden, NotFound
from beacon.ids import new_id
from beacon.models import Machine, Pull, ReviewFinding, ReviewRun
from beacon.reviews import run_rows
from beacon.reviews.service import MAX_LINE

# The agent's own bounds, which its results keep (agent/.../actions/review.py).
MAX_FINDINGS: Final = 200
MAX_TITLE: Final = 500
MAX_FILE: Final = 1_000
MAX_FAILURE: Final = 4_000
MAX_ERROR: Final = 2_000
MAX_COUNT: Final = 2**31 - 1

NOT_RUNNING: Final = "the review is not running"
AGENT_OFF: Final = "the agent is not enabled for this machine"


def _storable(value: str) -> str:
    if "\x00" in value or not value.strip():
        raise ValueError("must be text")
    return value.strip()


def _repo_path(value: str) -> str:
    """A file of the repository, by its plain path: it is shown, sent to GitHub
    and made a link of, where any other would lead somewhere else."""
    path = value.removeprefix("./")
    if not path.isprintable() or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("must be the path of a file in the repository")
    return path


Count = Annotated[StrictInt, Field(ge=0, le=MAX_COUNT)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindingIn(_In):
    title: Annotated[str, Field(max_length=MAX_TITLE), AfterValidator(_storable)]
    severity: Severity
    file: Annotated[
        str, Field(max_length=MAX_FILE), AfterValidator(_storable), AfterValidator(_repo_path)
    ]
    line: Annotated[StrictInt, Field(ge=0, le=MAX_LINE)]
    failure: Annotated[str, Field(max_length=MAX_FAILURE), AfterValidator(_storable)]


class TokensIn(_In):
    input: Annotated[StrictInt, Field(ge=0)]
    output: Annotated[StrictInt, Field(ge=0)]
    cache_read: Annotated[StrictInt, Field(ge=0)]
    cache_write: Annotated[StrictInt, Field(ge=0)]


class ResultIn(_In):
    """Exactly one of ``findings`` and ``error`` is null."""

    findings: Annotated[list[FindingIn], Field(max_length=MAX_FINDINGS)] | None
    error: Annotated[str, Field(max_length=MAX_ERROR), AfterValidator(_storable)] | None
    seconds: Count
    cost_usd: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None
    tokens: TokensIn | None
    tool_calls: Count
    blocked_calls: Count

    @model_validator(mode="after")
    def findings_or_error(self) -> Self:
        if (self.findings is None) == (self.error is None):
            raise ValueError("exactly one of findings and error is null")
        return self


async def own_run(
    db: AsyncSession, settings: Settings, machine: Principal, run_id: str
) -> ReviewRun:
    """The run, locked, for the machine it was sent to.

    Raises:
        Forbidden: the machine's agent, or all of them, are switched off.
        NotFound: no such run, or it is another machine's (said alike).
    """
    row = await db.get(Machine, machine.id)
    if not settings.agent_enabled or row is None or not row.agent_enabled:
        raise Forbidden(AGENT_OFF)
    run = await run_rows.locked(db, run_id)
    if run is None or run.machine_id != machine.id:
        raise NotFound(f"no review {run_id!r} for this machine")
    return run


async def store(
    db: AsyncSession, settings: Settings, machine: Principal, run_id: str, result: ResultIn
) -> None:
    """End the run with what its machine reported (the caller commits). The
    same report again changes nothing: the agent repeats one whose answer it
    did not get.

    Raises:
        Forbidden, NotFound: as ``own_run``.
        Conflict: the run is not running, and this is not the report that ended it.
    """
    run = await own_run(db, settings, machine, run_id)
    digest = audit.digest(result.model_dump(mode="json"))
    if run.status != RunStatus.RUNNING.value:
        if run.result_digest == digest:
            return
        raise Conflict(NOT_RUNNING)
    run.result_digest = digest
    run.seconds = result.seconds
    run.cost_usd = result.cost_usd
    run.tokens = None if result.tokens is None else result.tokens.model_dump()
    run.tool_calls = result.tool_calls
    run.blocked_calls = result.blocked_calls
    pull = await db.get_one(Pull, run.pull_id)
    found = Counter(finding.severity for finding in result.findings or [])
    if result.error is not None:
        await run_rows.fail(db, run, result.error)
    elif (gone := run_rows.moved(run.diff, pull.diff)) is not None:
        await run_rows.fail(db, run, gone)
    else:
        db.add_all(
            ReviewFinding(
                finding_id=new_id(),
                run_id=run.run_id,
                position=position,
                severity=finding.severity.value,
                title=finding.title,
                file=finding.file,
                line=finding.line,
                failure=finding.failure,
                state=FindingState.OPEN.value,
            )
            for position, finding in enumerate(result.findings or [])
        )
        await run_rows.end(db, run, RunStatus.DONE, None)
    done = run.status == RunStatus.DONE.value
    audit.record(
        db,
        machine,
        "review.result",
        target=run.run_id,
        payload={"digest": digest, "status": run.status},
        outcome="ok" if done else "error",
        # Counts only: the words are a model's.
        detail=audit.detail(
            status=run.status,
            findings=sum(found.values()) if done else None,
            high=found[Severity.HIGH] if done else None,
        ),
    )
