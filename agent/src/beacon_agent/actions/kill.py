"""``kill_session``: end a session a human started (Beacon archived it).

Beacon's own sessions are ended with ``stop_session``; this one is for the
rest, aimed by what the session's hooks reported: its tmux pane (``%12``,
``TMUX_PANE``) and the claude or omp process (the hook's parent). Nothing is
touched unless this machine's own checks agree (``guards``):

* the pane: it must exist on the user's tmux server (the default one, not
  this agent's ``tmux_socket``: a human started it) and a claude or omp must
  run in it. Escape (so no open dialog takes the Enter), ``/exit`` and Enter,
  then, if the agent is still there after ``grace_s``, ``kill-pane``. Not on
  Windows (no tmux there);
* the process: it must run claude or omp, in a folder under the allowed
  roots, and have started before ``started_before`` (the session's last
  event): a pid or a pane reused since by another session is never touched.
  SIGTERM, then SIGKILL after ``grace_s``; only that process, never its
  group (the terminal's other jobs share it).

A pane that is gone and a process that is gone are ``already_exited``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from beacon_agent import procs
from beacon_agent.actions import guards
from beacon_agent.actions.base import ActionFailed
from beacon_agent.config import Config
from beacon_agent.protocol import KillSession

POLL_S = 0.2
# After SIGKILL: how long to wait for the process to be gone.
KILL_WAIT_S = 2.0


class Killer:
    def __init__(self, config: Config) -> None:
        self.config = config

    def _configured(self) -> tuple[Any, ...]:
        return (self.config.claude_path, self.config.omp_path)

    async def tmux(self, *args: str) -> tuple[int, str] | None:
        """One command on the user's tmux server."""
        assert self.config.tmux_path is not None
        return await procs.run_capture([str(self.config.tmux_path), *args])

    async def kill(self, params: KillSession) -> dict[str, Any]:
        use_pane = (
            params.tmux_target is not None
            and not procs.IS_WINDOWS
            and self.config.tmux_path is not None
        )
        if use_pane:
            assert params.tmux_target is not None
            result = await self._kill_pane(params, params.tmux_target)
            if result is not None:
                return result
        if params.pid is not None:
            return await self._kill_pid(params, params.pid)
        if params.tmux_target is not None and not use_pane:
            raise ActionFailed("unsupported", "no tmux on this machine to find the pane in")
        return {"session_id": params.session_id, "already_exited": True}

    # --- by pane -------------------------------------------------------------------------

    async def _agents_in_pane(self, pane_pid: int) -> list[int]:
        """The claude and omp processes running under the pane's shell (or as it)."""
        table = await procs.process_table()
        children: dict[int, list[int]] = {}
        for pid, (ppid, _) in table.items():
            children.setdefault(ppid, []).append(pid)
        found, todo = [], [pane_pid]
        while todo:
            pid = todo.pop()
            entry = table.get(pid)
            if entry is not None and guards.is_agent_command(entry[1], self._configured()):
                found.append(pid)
            todo.extend(children.get(pid, []))
        return found

    async def _pane_pid(self, target: str) -> int | None:
        out = await self.tmux("display-message", "-p", "-t", target, "#{pane_pid}")
        if out is None or out[0] != 0 or not out[1].strip().isdigit():
            return None
        return int(out[1].strip())

    async def _kill_pane(self, params: KillSession, target: str) -> dict[str, Any] | None:
        """None when the pane is gone (the pid, if any, is tried next)."""
        pane_pid = await self._pane_pid(target)
        if pane_pid is None:
            return None
        agents = await self._agents_in_pane(pane_pid)
        if not agents:
            raise ActionFailed("not_allowed", f"no claude or omp runs in tmux pane {target}")
        # The pane id may have been reused: its agent must have been running when the session
        # last reported.
        for pid in agents:
            guards.started_in_time(pid, await procs.process_started(pid), params.started_before)
        await self.tmux("send-keys", "-t", target, "Escape")
        # A fixed, harmless text: never anything Beacon sent.
        await self.tmux("send-keys", "-t", target, "-l", "/exit")
        await self.tmux("send-keys", "-t", target, "Enter")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + params.grace_s
        while loop.time() < deadline:
            pane_pid = await self._pane_pid(target)
            if pane_pid is None or not await self._agents_in_pane(pane_pid):
                return {"session_id": params.session_id, "killed": False}
            await asyncio.sleep(POLL_S)
        await self.tmux("kill-pane", "-t", target)
        return {"session_id": params.session_id, "killed": True}

    # --- by process ----------------------------------------------------------------------

    async def _kill_pid(self, params: KillSession, pid: int) -> dict[str, Any]:
        command = await procs.command_line(pid)
        if command is None and not procs.pid_alive(pid):
            return {"session_id": params.session_id, "already_exited": True}
        cwd = await procs.process_cwd(pid)
        guards.killable_process(pid, command, cwd, self.config.allowed_roots, self._configured())
        guards.started_in_time(pid, await procs.process_started(pid), params.started_before)
        procs.signal_process(pid, hard=False)
        if await procs.wait_gone(pid, params.grace_s, None):
            return {"session_id": params.session_id, "killed": False}
        procs.signal_process(pid, hard=True)
        await procs.wait_gone(pid, KILL_WAIT_S, None)
        return {"session_id": params.session_id, "killed": True}
