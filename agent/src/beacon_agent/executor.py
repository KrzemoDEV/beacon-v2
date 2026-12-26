"""The executor the agent runs with: the actions, wired to this
machine's config and its registry of managed sessions.

Capabilities are found out once, at start: ``claude --version`` and
``claude --help`` (does this claude have ``--session-id``, and
``--permission-prompts``?). A claude without ``--session-id`` cannot run
headless sessions Beacon can link, so the capability is dropped with a
clear reason rather than failing later (PLAN-009 "Claude Code flag drift").
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from beacon_agent import procs
from beacon_agent.actions import guards
from beacon_agent.actions.base import ActionFailed, Executor
from beacon_agent.actions.headless import Headless
from beacon_agent.actions.kill import Killer
from beacon_agent.actions.listing import list_sessions_handler
from beacon_agent.actions.review import Reviews
from beacon_agent.actions.tmux import Tmux
from beacon_agent.config import Config
from beacon_agent.protocol import Action, KillSession, SendInput, StartSession, StopSession
from beacon_agent.registry import Managed, Registry

log = logging.getLogger(__name__)

VERSION = re.compile(r"\d+\.\d+[\w.\-]*")


class SessionExecutor(Executor):
    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self.registry = Registry(config.state_file)
        # Held from "is there room for one more session" until the new one
        # is registered, so concurrent starts cannot exceed max_concurrent.
        self.launching = asyncio.Lock()
        self.caps: dict[str, Any] = {"headless": False, "interactive": False, "resume": False}
        # Why there is no headless capability, when there is none.
        self.claude_problem: str | None = None
        self.headless = Headless(config, self.registry, self)
        self.tmux = Tmux(config, self.registry, self)
        self.handlers["list_sessions"] = list_sessions_handler(self.registry)
        self.handlers["start_session"] = self._start
        self.handlers["send_input"] = self._send
        self.handlers["stop_session"] = self._stop
        self.killer = Killer(config)
        self.handlers["kill_session"] = self._kill
        self.reviews = Reviews(config)
        self.handlers["review_pull"] = self.reviews.start

    # --- capabilities ----------------------------------------------------------------

    async def detect(self) -> None:
        # preset_session_id: start_session takes the new session's id from
        # Beacon (a session started for a task).
        caps: dict[str, Any] = {
            "headless": False,
            "interactive": False,
            "resume": False,
            "preset_session_id": True,
        }
        try:
            claude = guards.claude_executable(self.config.claude_path)
        except ActionFailed as exc:
            self.claude_problem = exc.message
            claude = None
        if claude is not None:
            version = await procs.run_capture([claude, "--version"])
            helptext = await procs.run_capture([claude, "--help"])
            if version is None or helptext is None:
                self.claude_problem = f"{claude} does not answer --version/--help"
            else:
                found = VERSION.search(version[1])
                caps["claude"] = found.group(0) if found else version[1].strip()[:50]
                if "--session-id" in helptext[1]:
                    caps["headless"] = caps["resume"] = True
                    self.claude_problem = None
                else:
                    self.claude_problem = f"{claude} has no --session-id; update Claude Code"
                caps["permission_prompts"] = "--permission-prompts" in helptext[1]
        if self.claude_problem:
            log.warning("no headless sessions: %s", self.claude_problem)
        # Interactive sessions need tmux 3+, so never on Windows (PLAN-009
        # open question 1: unsupported there in v2.0).
        tmux_version = None if procs.IS_WINDOWS else await self.tmux.version()
        if tmux_version is not None:
            caps["tmux"] = tmux_version
        caps["interactive"] = bool(tmux_version and caps["headless"])
        # omp runs interactive only, so it needs tmux too.
        omp_version = await self._detect_omp() if tmux_version is not None else None
        if omp_version is not None:
            caps["omp"] = omp_version
        # Sessions a human started can be ended by pid everywhere, by tmux pane where
        # there is tmux (actions/kill.py).
        caps["kill_session"] = True
        # Said only when it is so: a Beacon from before reviews refuses a hello that names them.
        if await self.reviews.detect():
            caps["review_pull"] = True
        self.caps = caps

    async def _detect_omp(self) -> str | None:
        """omp's version if it can be started: a runnable omp whose --help
        lists --session-id (how Beacon links the session it starts)."""
        try:
            omp = guards.omp_executable(self.config.omp_path)
        except ActionFailed as exc:
            if self.config.omp_path is not None:
                log.warning("no omp sessions: %s", exc.message)
            return None
        version = await procs.run_capture([omp, "--version"])
        helptext = await procs.run_capture([omp, "--help"])
        if version is None or helptext is None:
            log.warning("no omp sessions: %s does not answer --version/--help", omp)
            return None
        if "--session-id" not in helptext[1]:
            log.warning("no omp sessions: %s has no --session-id; update omp", omp)
            return None
        found = VERSION.search(version[1])
        return found.group(0) if found else version[1].strip()[:50]

    def capabilities(self) -> dict[str, Any]:
        return dict(self.caps)

    def orphan_on_restart(self) -> bool:
        return procs.breakaway_refused

    # --- lifecycle --------------------------------------------------------------------

    async def start(self) -> None:
        await self.detect()
        await self.headless.adopt()
        await self.tmux.adopt()
        self.reviews.recover()

    async def close(self) -> None:
        await self.headless.close()
        await self.tmux.close()
        await self.reviews.close()

    def managed(self) -> list[dict[str, Any]]:
        return [m.public() for m in self.registry.running()]

    def running(self) -> int:
        return len(self.registry.running())

    # --- the actions ------------------------------------------------------------------

    def _managed(self, session_id: str) -> Managed:
        managed = self.registry.get(session_id)
        if managed is None:
            # Never a session a human started: only the agent's own.
            raise ActionFailed("not_managed", f"{session_id} was not started by this agent")
        return managed

    async def _start(self, action: Action) -> dict[str, Any]:
        params = action.params
        assert isinstance(params, StartSession)
        if params.tool == "omp" and params.mode == "headless":
            raise ActionFailed("unsupported", "omp sessions can only be interactive")
        if params.session_id is not None and self.registry.get(params.session_id) is not None:
            raise ActionFailed("invalid_params", f"session {params.session_id} exists already")
        if params.mode == "headless":
            return await self.headless.start(params)
        return await self.tmux.start(params)

    async def _send(self, action: Action) -> dict[str, Any]:
        params = action.params
        assert isinstance(params, SendInput)
        managed = self._managed(params.session_id)
        if managed.mode == "headless":
            return await self.headless.send(managed, params)
        return await self.tmux.send(managed, params)

    async def _stop(self, action: Action) -> dict[str, Any]:
        params = action.params
        assert isinstance(params, StopSession)
        managed = self._managed(params.session_id)
        if managed.mode == "headless":
            return await self.headless.stop(managed, params)
        return await self.tmux.stop(managed, params)

    async def _kill(self, action: Action) -> dict[str, Any]:
        params = action.params
        assert isinstance(params, KillSession)
        managed = self.registry.get(params.session_id)
        if managed is not None:
            # One of this agent's own: stopped the way it was started.
            stop = StopSession(session_id=params.session_id, grace_s=params.grace_s)
            if managed.mode == "headless":
                return await self.headless.stop(managed, stop)
            return await self.tmux.stop(managed, stop)
        return await self.killer.kill(params)


def build_executor(config: Config) -> Executor:
    return SessionExecutor(config)
