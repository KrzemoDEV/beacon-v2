"""CI checks of a pull request's head commit, and what they allow (docs/github.md).

Pure: what was read from GitHub comes in (``github.ci``), the state and the
merge refusal come out. **Unknown is never green**: while the check runs or the
commit statuses could not be read, nothing is reported as passed.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

# Named in one refusal or summary; more would be noise.
MAX_NAMED: Final = 3


class CheckState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class CiState(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    PENDING = "pending"
    # Read, and the commit has no checks.
    NONE = "none"
    UNKNOWN = "unknown"


class CiSource(StrEnum):
    """What is read from GitHub, each with a permission of its own."""

    CHECK_RUNS = "check_runs"
    STATUSES = "commit_statuses"
    REQUIRED = "required_checks"


@dataclass(frozen=True, slots=True)
class Check:
    # Other people's text: shown as text.
    name: str
    state: CheckState
    # None: which checks are required could not be read.
    required: bool | None
    # A page on the configured GitHub host.
    url: str


@dataclass(frozen=True, slots=True)
class CiReport:
    checks: tuple[Check, ...]
    # What could not be read.
    unread: frozenset[CiSource] = frozenset()

    def _in(self, *states: CheckState) -> list[Check]:
        return [check for check in self.checks if check.state in states]

    @property
    def state(self) -> CiState:
        if self._in(CheckState.FAILED):
            return CiState.FAILED
        if self._in(CheckState.QUEUED, CheckState.RUNNING):
            return CiState.PENDING
        if self.unread & {CiSource.CHECK_RUNS, CiSource.STATUSES}:
            return CiState.UNKNOWN
        return CiState.PASSED if self.checks else CiState.NONE

    @property
    def not_passed(self) -> list[Check]:
        """The failed ones, then the unfinished ones."""
        return [
            *self._in(CheckState.FAILED),
            *self._in(CheckState.QUEUED, CheckState.RUNNING),
        ]

    @property
    def headline(self) -> Check | None:
        """The check the state is about, a required one first; None unless one
        failed or has not finished."""
        unfinished = (CheckState.QUEUED, CheckState.RUNNING)
        worst = self._in(CheckState.FAILED) or self._in(*unfinished)
        return next((c for c in worst if c.required), worst[0] if worst else None)

    @property
    def refusal(self) -> str | None:
        """Why the checks do not allow a merge; None when they do, or when
        which are required is not known (GitHub still enforces it)."""
        for states, why in (
            ((CheckState.FAILED,), "failed"),
            ((CheckState.QUEUED, CheckState.RUNNING), "not finished"),
        ):
            names = list(dict.fromkeys(c.name for c in self._in(*states) if c.required))
            if names:
                shown = ", ".join(repr(name) for name in names[:MAX_NAMED])
                more = len(names) - MAX_NAMED
                return f"required checks {why}: {shown}" + (f" and {more} more" if more > 0 else "")
        return None
