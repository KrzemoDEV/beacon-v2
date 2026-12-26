"""Starting and stopping processes, per operating system.

Every process is started from an argv list with ``shell=False`` semantics
(``asyncio.create_subprocess_exec``): no shell parses anything, on any OS.
The prompt goes on stdin, never in argv: no quoting, no length limit, and
it does not show up in ``ps``.

A headless run must outlive the agent (a restart or an upgrade must not
kill a session that is working), so it gets its own process group and its
output goes straight to a file, not to a pipe the agent would have to
drain:

* POSIX: ``start_new_session=True`` (a new session and process group), so a
  signal to the agent's group never reaches it; stopping it signals its
  whole group.
* Windows: ``CREATE_NEW_PROCESS_GROUP`` (so ``CTRL_BREAK_EVENT`` can be sent
  to it, by a helper on its console: see ``winbreak.py``)
  and ``CREATE_BREAKAWAY_FROM_JOB`` (so the Scheduled Task's job
  object, which is killed when the task restarts, does not take it along).
  If the job forbids breakaway, the spawn is retried without it and the
  agent reports ``orphan_on_restart`` in its hello.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
# The Windows constants exist only on Windows; spelled out so this module
# imports (and is type-checked) everywhere.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
STILL_ACTIVE = 259
PROCESS_COMMAND_LINE_INFORMATION = 60  # NtQueryInformationProcess class
KILL_AFTER_TERM_S = 5.0


class SpawnError(Exception):
    pass


# Set when a Windows spawn had to fall back to staying in the job.
breakaway_refused = False


def creationflags(*, breakaway: bool) -> int:
    if not IS_WINDOWS:
        return 0
    flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    return flags | CREATE_BREAKAWAY_FROM_JOB if breakaway else flags


async def spawn(
    argv: list[str],
    *,
    cwd: Path,
    stdin: str | IO[bytes],
    stdout: IO[bytes],
    stderr: IO[bytes],
    env: dict[str, str] | None = None,
) -> asyncio.subprocess.Process:
    """Start ``argv`` detached from the agent. ``stdin``: a text it is fed, or an open
    file it reads itself (then nothing here waits for it to read). ``env``: its
    whole environment; None: the agent's own. Raises SpawnError."""
    global breakaway_refused
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "stdin": subprocess.PIPE if isinstance(stdin, str) else stdin,
        "stdout": stdout,
        "stderr": stderr,
    }
    if env is not None:
        kwargs["env"] = env
    if IS_WINDOWS:
        kwargs["creationflags"] = creationflags(breakaway=not breakaway_refused)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
    except PermissionError as exc:
        if not IS_WINDOWS or breakaway_refused:
            raise SpawnError(str(exc)) from exc
        # "Access denied": the job object does not allow breakaway.
        log.warning("cannot break away from the job object; runs end with the agent's task")
        breakaway_refused = True
        kwargs["creationflags"] = creationflags(breakaway=False)
        try:
            proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
        except OSError as again:
            raise SpawnError(str(again)) from again
    except OSError as exc:
        raise SpawnError(str(exc)) from exc
    if not isinstance(stdin, str):
        return proc
    assert proc.stdin is not None
    try:
        proc.stdin.write(stdin.encode("utf-8"))
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        log.warning("the process closed its stdin before reading the prompt")
    finally:
        proc.stdin.close()
        with contextlib.suppress(Exception):
            await proc.stdin.wait_closed()
    return proc


def pid_alive(pid: int) -> bool:
    """Is a process with this id running? (For runs started by an earlier
    agent, which this one cannot ``wait()`` for.)"""
    if pid <= 0:
        return False
    if IS_WINDOWS:
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)  # signal 0: only checks that the process exists
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    return True


async def is_run_of(pid: int, session_id: str) -> bool:
    """Is ``pid`` still the claude run of ``session_id``? After a reboot (or
    a long while) the pid an earlier agent wrote down can belong to an
    unrelated process, which must be neither waited for nor signalled; its
    command line (``--session-id``/``--resume <id>``) says whether it is
    ours. A process whose command line cannot be read is not ours."""
    if not pid_alive(pid):
        return False
    if sys.platform == "win32":
        command = _windows_command_line(pid)
        return command is not None and session_id in command
    ps = shutil.which("ps") or "/bin/ps"
    found = await run_capture([ps, "-ww", "-o", "command=", "-p", str(pid)])
    return found is not None and found[0] == 0 and session_id in found[1]


async def command_line(pid: int) -> str | None:
    """Process ``pid``'s command line, or None (gone, or unreadable)."""
    if not pid_alive(pid):
        return None
    if sys.platform == "win32":
        return _windows_command_line(pid)
    ps = shutil.which("ps") or "/bin/ps"
    found = await run_capture([ps, "-ww", "-o", "command=", "-p", str(pid)])
    if found is None or found[0] != 0 or not found[1].strip():
        return None
    return found[1].strip()


async def process_table() -> dict[int, tuple[int, str]]:
    """Every process this user can see: pid -> (parent pid, command line). POSIX only;
    empty when ``ps`` cannot run."""
    ps = shutil.which("ps") or "/bin/ps"
    found = await run_capture([ps, "-A", "-ww", "-o", "pid=,ppid=,command="])
    if found is None or found[0] != 0:
        return {}
    table: dict[int, tuple[int, str]] = {}
    for line in found[1].splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) == 3 else "")
    return table


async def process_cwd(pid: int) -> str | None:
    """Process ``pid``'s working directory, or None where it cannot be read (gone, not
    ours, or Windows, which keeps it in the process's own memory)."""
    if sys.platform == "win32":
        return None
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            return None
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"
    found = await run_capture([lsof, "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    if found is None or found[0] != 0:
        return None
    for line in found[1].splitlines():
        if line.startswith("n/"):
            return line[1:]
    return None


def parse_etime(text: str) -> int | None:
    """``ps -o etime`` (``[[dd-]hh:]mm:ss``) in seconds, or None."""
    days, _, clock = text.strip().rpartition("-")
    parts = clock.split(":")
    if (days and not days.isdigit()) or not 2 <= len(parts) <= 3:
        return None
    if not all(part.isdigit() for part in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds + int(days or 0) * 86_400


async def process_started(pid: int) -> datetime | None:
    """When process ``pid`` started (to the second), or None when that cannot be read."""
    if sys.platform == "win32":
        return _windows_started(pid)
    ps = shutil.which("ps") or "/bin/ps"
    found = await run_capture([ps, "-o", "etime=", "-p", str(pid)])
    if found is None or found[0] != 0:
        return None
    elapsed = parse_etime(found[1])
    if elapsed is None:
        return None
    return datetime.now(UTC) - timedelta(seconds=elapsed)


def _windows_started(pid: int) -> datetime | None:
    """The creation time GetProcessTimes reports, or None."""
    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime  # 100 ns since 1601
        return datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
    finally:
        kernel32.CloseHandle(handle)


def signal_process(pid: int, *, hard: bool) -> None:
    """SIGTERM (or SIGKILL with ``hard``) to the one process, not its group: a session a
    human started shares its group with whatever else runs in that terminal."""
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if sys.platform == "win32":
            _windows_terminate(pid)
        else:
            os.kill(pid, signal.SIGKILL if hard else signal.SIGTERM)


def _windows_command_line(pid: int) -> str | None:
    """The command line of process ``pid`` as the kernel keeps it, or None
    (gone, or not ours to open). Windows has no ``ps``; this is the
    ProcessCommandLineInformation query (Windows 8.1 and later)."""
    import ctypes
    from ctypes import wintypes

    if sys.platform != "win32":
        raise RuntimeError("Windows only")

    class UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),  # in bytes, without a terminator
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.c_void_p),
        ]

    # Own instances with full signatures: a HANDLE is pointer-sized, and the
    # shared ``ctypes.windll`` functions would pass it as a 32-bit int.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
    query.restype = ctypes.c_long  # NTSTATUS, 0 is success
    query.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        # First ask for the size (the call fails, saying how much it needs).
        size = wintypes.ULONG()
        query(handle, PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size))
        if size.value < ctypes.sizeof(UnicodeString):
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if query(handle, PROCESS_COMMAND_LINE_INFORMATION, buffer, size, ctypes.byref(size)):
            return None
        # The buffer starts with a UNICODE_STRING pointing at the text after it.
        text = UnicodeString.from_buffer(buffer)
        return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
    finally:
        kernel32.CloseHandle(handle)


def _windows_pid_alive(pid: int) -> bool:
    # os.kill on Windows *terminates* for any signal but the two console
    # events, so it cannot be used as a probe; ask the kernel instead.
    import ctypes

    # A literal platform test, so mypy checks this body only on Windows.
    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


async def interrupt(pid: int) -> None:
    """The polite stop: SIGINT to the group (POSIX), CTRL_BREAK (Windows)."""
    # Literal ``sys.platform`` tests (not IS_WINDOWS): mypy narrows on
    # these, so each OS type-checks only the calls it really has.
    if sys.platform == "win32":
        # Not os.kill: the run is on a console of its own, which an event
        # sent from here never reaches (see winbreak.py).
        found = await run_capture([sys.executable, "-m", "beacon_agent.winbreak", str(pid)])
        if found is None or found[0] != 0:
            why = found[1].strip() if found is not None else "the helper did not run"
            log.warning("cannot send CTRL_BREAK to %s: %s", pid, why)
        return
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(pid, signal.SIGINT)


def terminate(pid: int) -> None:
    """SIGTERM to the group (Claude Code runs its SessionEnd hook on it);
    TerminateProcess on Windows."""
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if sys.platform == "win32":
            _windows_terminate(pid)
        else:
            os.killpg(pid, signal.SIGTERM)


def kill(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if sys.platform == "win32":
            _windows_terminate(pid)
        else:
            os.killpg(pid, signal.SIGKILL)


def _windows_terminate(pid: int) -> None:
    import ctypes

    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if handle:
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


async def wait_gone(pid: int, seconds: float, proc: asyncio.subprocess.Process | None) -> bool:
    """Wait up to ``seconds`` for the process to end; True if it did."""
    if proc is not None:
        try:
            await asyncio.wait_for(proc.wait(), seconds)
            return True
        except TimeoutError:
            return False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        if not pid_alive(pid):
            return True
        await asyncio.sleep(0.1)
    return not pid_alive(pid)


async def stop(pid: int, grace_s: float, proc: asyncio.subprocess.Process | None = None) -> None:
    """Interrupt, then after ``grace_s`` terminate, then after 5 s more kill."""
    await interrupt(pid)
    if await wait_gone(pid, grace_s, proc):
        return
    terminate(pid)
    if await wait_gone(pid, KILL_AFTER_TERM_S, proc):
        return
    kill(pid)
    await wait_gone(pid, 2.0, proc)


async def kill_and_reap(proc: asyncio.subprocess.Process) -> None:
    """End a short helper command that ran out of time, and wait for it, so
    no killed process is left behind unreaped."""
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    await proc.wait()


async def run_capture(argv: list[str], seconds: float = 5.0) -> tuple[int, str] | None:
    """Run a short command (``claude --version``, ``tmux -V``) and return
    (exit code, stdout+stderr), or None when it cannot run or times out.
    Bounded and never raising, like the reporter's ``tmux_capture``."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=creationflags(breakaway=False),
        )
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), seconds)
    except TimeoutError:
        await kill_and_reap(proc)
        return None
    except asyncio.CancelledError:
        # The caller was cancelled: the child must not outlive it, running
        # and never awaited.
        await kill_and_reap(proc)
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace")
