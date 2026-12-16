"""Send CTRL_BREAK to a headless run on Windows: ``python -m beacon_agent.winbreak <pid>``.

A headless run has a console of its own (``CREATE_NO_WINDOW`` gives it a
hidden one), and ``GenerateConsoleCtrlEvent`` (what ``os.kill(pid,
CTRL_BREAK_EVENT)`` calls) reaches only processes on the caller's console:
sent from the agent, the event never arrives. So ``procs.interrupt`` runs
this module as a short helper process, which leaves its own console,
attaches to the run's and sends the event there. The agent keeps its
console (and its standard handles) untouched.

The event goes to the run's process group only (the run was started with
``CREATE_NEW_PROCESS_GROUP``, so its pid is the group id); this helper is
started in a group of its own and is not in it. Exit code 0 when the event
was sent, 1 with the reason on stdout when not.
"""

from __future__ import annotations

import ctypes
import sys

CTRL_BREAK_EVENT = 1


def send_ctrl_break(pid: int) -> str | None:
    """Send the event to ``pid``'s group on its console; None, or why not."""
    # A literal platform test, so mypy checks this body only on Windows.
    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        return f"cannot attach to its console: {ctypes.FormatError(ctypes.get_last_error())}"
    if not kernel32.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, pid):
        return f"cannot send the event: {ctypes.FormatError(ctypes.get_last_error())}"
    return None


def main(argv: list[str]) -> int:
    problem = send_ctrl_break(int(argv[0]))
    if problem is not None:
        print(problem)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
