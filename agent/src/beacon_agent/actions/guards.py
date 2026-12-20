"""The agent's own checks, made on this machine whatever Beacon sent
(defence in depth: a compromised server still cannot start a session
outside the allowed roots, with a shim, or past the concurrency limit)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path, PurePath

from beacon_agent.actions.base import ActionFailed
from beacon_agent.procs import IS_WINDOWS
from beacon_agent.protocol import ErrorCode


def _plain(path: str | Path) -> PurePath:
    """``path`` with ``.`` and ``..`` collapsed as text, without asking the
    filesystem anything."""
    return PurePath(os.path.normpath(str(path)))


def allowed_cwd(cwd: str, roots: tuple[Path, ...]) -> Path:
    """``cwd`` resolved (symlinks followed), if it is an existing directory
    under one of ``roots``.

    The path is checked as text first and the filesystem is only touched for
    a path that already sits under a root: resolving a hostile path could
    make the machine look up a network share (``\\\\server\\x`` on Windows)
    or wake an automounter. Then it is resolved, so ``..`` and symlinks
    pointing out of a root are judged by the real place they name, and
    checked again against the resolved roots."""
    if not roots:
        raise ActionFailed(
            "cwd_not_allowed", "no allowed_roots are configured on this machine: nothing may start"
        )
    if cwd.startswith(("\\\\", "//")):  # UNC shares and \\?\ device paths
        raise ActionFailed("cwd_not_allowed", f"{cwd!r}: network and device paths are refused")
    plain = _plain(cwd)
    real_roots = []
    for root in roots:
        try:
            real_roots.append(root.resolve(strict=True))
        except (OSError, RuntimeError):
            continue
    forms = [_plain(root) for root in roots] + [_plain(root) for root in real_roots]
    if not plain.is_absolute() or not any(plain.is_relative_to(form) for form in forms):
        raise ActionFailed("cwd_not_allowed", f"{cwd!r} is not under an allowed root")
    try:
        real = Path(plain).resolve(strict=True)
    except (OSError, RuntimeError):
        raise ActionFailed("cwd_not_allowed", f"{cwd!r} does not exist on this machine") from None
    if not real.is_dir():
        raise ActionFailed("cwd_not_allowed", f"{cwd!r} is not a directory")
    # is_relative_to: True when `real` is the root or inside it.
    if not any(real.is_relative_to(root) for root in real_roots):
        raise ActionFailed("cwd_not_allowed", f"{cwd!r} is not under an allowed root")
    return real


def tools_permitted(rules: tuple[str, ...] | list[str], permitted: tuple[str, ...]) -> None:
    """Every tool rule Beacon asked for must be one this machine's config
    lists, exactly. A rule such as ``Bash`` lets a session run commands
    without asking, so the machine decides which ones it accepts."""
    refused = [rule for rule in rules if rule not in permitted]
    if refused:
        raise ActionFailed(
            "invalid_params",
            f"tool rules not in this machine's allowed_tools: {', '.join(map(repr, refused))}",
        )


def _executable(path: Path | None, key: str, code: ErrorCode, exe: str) -> str:
    if path is None:
        raise ActionFailed(code, f"{key} is not configured on this machine")
    if IS_WINDOWS and path.suffix.lower() != ".exe":
        # A .cmd or .bat shim is run by cmd.exe, which re-parses its
        # arguments (the "BatBadBut" class of bugs): only the native exe.
        raise ActionFailed(
            code,
            f"{path} is not {exe}.exe; .cmd/.bat shims are refused, point {key} "
            "at the native executable",
        )
    if not path.is_file():
        raise ActionFailed(code, f"{path} does not exist")
    if not IS_WINDOWS and not os.access(path, os.X_OK):
        raise ActionFailed(code, f"{path} is not executable")
    return str(path)


def claude_executable(path: Path | None) -> str:
    """The configured claude, if it can be run as a native executable."""
    return _executable(path, "claude_path", "claude_missing", "claude")


def omp_executable(path: Path | None) -> str:
    """The configured omp, under the same rules as claude."""
    return _executable(path, "omp_path", "omp_missing", "omp")


# The programs kill_session may end: a coding agent, never anything else.
AGENT_PROGRAMS = frozenset({"claude", "omp"})
# Programs that run a script named after them (``node .../claude``): only then does the
# second word count. ``vim claude`` or ``tail -f claude`` is an editor or a pager.
INTERPRETERS = frozenset({"node", "bun", "deno"})
# How far the machine's clock may be behind Beacon's for a process start to still count as
# "before the session's last event".
START_SKEW = timedelta(seconds=60)


def _program(token: str) -> str:
    return PurePath(token.strip('"')).name.lower().removesuffix(".exe")


def is_agent_command(command: str, configured: tuple[Path | None, ...] = ()) -> bool:
    """Does this command line run claude or omp? Its program, or the script an
    interpreter runs (``node .../claude``), is named so or is the configured
    claude_path / omp_path."""
    paths = {str(path) for path in configured if path is not None}
    words = command.split()[:2]
    if not words:
        return False

    def agent(token: str) -> bool:
        return _program(token) in AGENT_PROGRAMS or token.strip('"') in paths

    if agent(words[0]):
        return True
    first = _program(words[0])
    interpreter = first in INTERPRETERS or first.startswith("python")
    return interpreter and len(words) == 2 and agent(words[1])


def started_in_time(pid: int, started: datetime | None, before: datetime) -> None:
    """The process was running when the session last reported: one started later reuses
    the session's pid or pane and belongs to someone else."""
    if started is None:
        raise ActionFailed("not_allowed", f"when process {pid} started cannot be read")
    if started > before + START_SKEW:
        raise ActionFailed(
            "not_allowed", f"process {pid} started after the session last reported: not its process"
        )


def killable_process(
    pid: int,
    command: str | None,
    cwd: str | None,
    roots: tuple[Path, ...],
    configured: tuple[Path | None, ...],
) -> None:
    """A process kill_session may end: it runs claude or omp, and works in a folder under
    the allowed roots. Where the folder cannot be read (Windows), only the configured
    claude or omp executable itself qualifies."""
    if command is None or not is_agent_command(command, configured):
        raise ActionFailed("not_allowed", f"process {pid} is not a claude or omp session")
    if cwd is None:
        if IS_WINDOWS and command.split()[0].strip('"') in {
            str(path) for path in configured if path is not None
        }:
            return
        raise ActionFailed("not_allowed", f"the folder process {pid} works in cannot be read")
    try:
        allowed_cwd(cwd, roots)
    except ActionFailed as exc:
        raise ActionFailed("not_allowed", f"process {pid}: {exc.message}") from None


def capacity(running: int, max_concurrent: int) -> None:
    if running >= max_concurrent:
        raise ActionFailed(
            "limit_reached", f"{running} sessions are running; this machine allows {max_concurrent}"
        )
