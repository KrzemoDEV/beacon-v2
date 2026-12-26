"""Headless sessions: ``claude -p`` with the prompt on stdin.

The session id is chosen here (``uuid4()``) and passed as ``--session-id``,
so the hooks the reporter sends carry the same id and Beacon can link the
session to the action that started it without guessing.

Output goes straight to ``~/.beacon/agent/runs/<id>.jsonl`` (stream-json),
so a run survives an agent restart; when the process ends, the last
``result`` line gives the outcome sent as ``session_exited``.

No ``--bare``: bare mode skips the user's hooks, and hooks are how Beacon
sees the session. ``--permission-prompts none`` (when this claude has it)
makes an unattended run deny instead of waiting for a click nobody gives.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beacon_agent import procs
from beacon_agent.actions import guards
from beacon_agent.actions.base import TASK_SESSION_ENV, ActionFailed
from beacon_agent.config import Config
from beacon_agent.private import private_dir, private_file
from beacon_agent.protocol import (
    RESULT_TEXT_LIMIT,
    SendInput,
    StartSession,
    StopSession,
    clean_text,
)
from beacon_agent.registry import Managed, Registry

if TYPE_CHECKING:  # only for the type checker: no import cycle at run time
    from beacon_agent.executor import SessionExecutor

log = logging.getLogger(__name__)

# How much of a run file's end is read to find its result line.
TAIL_BYTES = 1024 * 1024
WATCH_POLL_S = 1.0


def outcome(run_file: Path) -> dict[str, Any]:
    """What the run's last ``result`` line says (stream-json), made safe to
    send: no control characters, no cost that is not a finite number."""
    try:
        with run_file.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - TAIL_BYTES))
            tail = handle.read().decode("utf-8", "replace")
    except OSError:
        return {}
    found: dict[str, Any] = {}
    for line in tail.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("type") == "result":
            found = item
    data: dict[str, Any] = {}
    if isinstance(found.get("result"), str):
        data["result_text"] = clean_text(found["result"])[:RESULT_TEXT_LIMIT]
    cost = found.get("total_cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and math.isfinite(cost):
        data["cost_usd"] = float(cost)
    if isinstance(found.get("is_error"), bool):
        data["is_error"] = found["is_error"]
    return data


class Headless:
    def __init__(self, config: Config, registry: Registry, executor: SessionExecutor) -> None:
        self.config = config
        self.registry = registry
        self.executor = executor
        # The processes this agent started (it can wait() for these).
        self.procs: dict[str, asyncio.subprocess.Process] = {}
        self._watchers: set[asyncio.Task[None]] = set()

    def run_file(self, session_id: str) -> Path:
        return self.config.runs_dir / f"{session_id}.jsonl"

    def _argv(self, managed: Managed, *, resume: bool) -> list[str]:
        claude = guards.claude_executable(self.config.claude_path)
        argv = [claude, "-p"]
        argv += ["--resume", managed.session_id] if resume else ["--session-id", managed.session_id]
        argv += ["--output-format", "stream-json", "--verbose"]
        argv += ["--permission-mode", managed.permission_mode]
        if self.executor.caps.get("permission_prompts"):
            argv += ["--permission-prompts", "none"]
        if managed.model:
            argv += ["--model", managed.model]
        if managed.allowed_tools:
            # Last on purpose: the option takes every value up to the next
            # flag, and nothing follows it (the prompt is on stdin).
            argv += ["--allowedTools", *managed.allowed_tools]
        return argv

    async def _launch(self, managed: Managed, text: str, *, resume: bool) -> int:
        argv = self._argv(managed, resume=resume)
        # The transcripts are the user's: only they may open the directory,
        # and each file is created private (not created, then narrowed).
        private_dir(self.config.runs_dir)
        run_file = self.run_file(managed.session_id)
        err_file = run_file.with_suffix(".err")
        # Append: a resumed session's output follows its first run's.
        with (
            os.fdopen(private_file(run_file), "ab") as out,
            os.fdopen(private_file(err_file), "ab") as err,
        ):
            try:
                proc = await procs.spawn(
                    argv,
                    cwd=Path(managed.cwd),
                    stdin=text,
                    stdout=out,
                    stderr=err,
                    # Every run of a session started for a task, resumes too.
                    env={**os.environ, TASK_SESSION_ENV: managed.session_id}
                    if managed.for_task
                    else None,
                )
            except procs.SpawnError as exc:
                raise ActionFailed("spawn_failed", f"cannot start claude: {exc}") from None
        self.procs[managed.session_id] = proc
        self._watch(managed.session_id, proc.pid, proc)
        return proc.pid

    async def start(self, params: StartSession) -> dict[str, Any]:
        cwd = guards.allowed_cwd(params.cwd, self.config.allowed_roots)
        guards.tools_permitted(params.allowed_tools, self.config.allowed_tools)
        if not self.executor.caps.get("headless"):
            raise ActionFailed("unsupported", self.executor.claude_problem or "no headless claude")
        assert params.prompt is not None  # the protocol requires one for headless
        managed = Managed(
            session_id=params.session_id or str(uuid.uuid4()),
            mode="headless",
            cwd=str(cwd),
            permission_mode=params.permission_mode,
            allowed_tools=list(params.allowed_tools),
            model=params.model,
            name=params.name,
            for_task=params.session_id is not None,
        )
        # Checking the limit and counting the new run are one step, so two
        # starts arriving together cannot both pass the check.
        async with self.executor.launching:
            guards.capacity(self.executor.running(), self.config.max_concurrent)
            pid = await self._launch(managed, params.prompt, resume=False)
            managed.pid = pid
            self.registry.add(managed)
        return {"session_id": managed.session_id, "mode": "headless", "pid": pid}

    async def send(self, managed: Managed, params: SendInput) -> dict[str, Any]:
        """Resume a finished headless session with ``text`` as the next turn."""
        if not params.submit:
            raise ActionFailed("invalid_params", "a headless session takes whole messages")
        if not self.executor.caps.get("resume"):
            raise ActionFailed("unsupported", "this claude cannot resume sessions")
        # Checked again: the config may have changed since the start.
        guards.allowed_cwd(managed.cwd, self.config.allowed_roots)
        guards.tools_permitted(managed.allowed_tools, self.config.allowed_tools)
        # The same lock as a start: two inputs arriving together must not
        # both resume the session.
        async with self.executor.launching:
            if managed.state == "running":
                raise ActionFailed("busy", "the session's run has not finished; send it later")
            guards.capacity(self.executor.running(), self.config.max_concurrent)
            pid = await self._launch(managed, params.text, resume=True)
            managed.state = "running"
            managed.pid = pid
            managed.exited_at = None
            managed.exit_code = None
            managed.runs += 1
            self.registry.save()
        return {"session_id": managed.session_id, "mode": "headless", "pid": pid, "resumed": True}

    async def stop(self, managed: Managed, params: StopSession) -> dict[str, Any]:
        if managed.state != "running" or managed.pid is None:
            return {"session_id": managed.session_id, "already_exited": True}
        proc = self.procs.get(managed.session_id)
        await procs.stop(managed.pid, params.grace_s, proc)
        exit_code = proc.returncode if proc is not None else None
        return {"session_id": managed.session_id, "exit_code": exit_code}

    # --- watching runs ---------------------------------------------------------------

    def _watch(self, session_id: str, pid: int, proc: asyncio.subprocess.Process | None) -> None:
        task = asyncio.create_task(self._wait_and_report(session_id, pid, proc))
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)

    async def _wait_and_report(
        self, session_id: str, pid: int, proc: asyncio.subprocess.Process | None
    ) -> None:
        if proc is not None:
            exit_code: int | None = await proc.wait()
        else:
            # Started by an earlier agent: poll until it is gone. Its exit
            # code is not ours to read.
            while procs.pid_alive(pid):  # noqa: ASYNC110 (no event to wait on)
                await asyncio.sleep(WATCH_POLL_S)
            exit_code = None
        self.procs.pop(session_id, None)
        await self._report(session_id, exit_code)

    async def _report(self, session_id: str, exit_code: int | None) -> None:
        self.registry.mark_exited(session_id, exit_code)
        data = {"session_id": session_id, "exit_code": exit_code}
        data.update(outcome(self.run_file(session_id)))
        log.info("session %s exited (%s)", session_id, exit_code)
        if self.executor.emit is not None:
            await self.executor.emit("session_exited", data)

    async def adopt(self) -> None:
        """At start: keep watching runs an earlier agent started, and
        report the ones that ended while no agent was running."""
        for managed in self.registry.running():
            if managed.mode != "headless":
                continue
            if managed.pid is not None and await procs.is_run_of(managed.pid, managed.session_id):
                self._watch(managed.session_id, managed.pid, None)
            else:
                await self._report(managed.session_id, None)

    async def close(self) -> None:
        # Stop watching (the runs themselves keep going).
        for task in list(self._watchers):
            task.cancel()
        await asyncio.gather(*self._watchers, return_exceptions=True)
