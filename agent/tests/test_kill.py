"""``kill_session``: a session a human started, ended by pid or tmux pane, and only when
the agent's own guards agree it is a claude or omp under the allowed roots."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beacon_agent import procs, protocol
from beacon_agent.actions import guards
from beacon_agent.executor import SessionExecutor
from tests.fakes import make_config
from tests.test_headless import act, error, ok

SESSION = "3f0c2a8e-5b7d-4c1e-9a6f-0d1e2f3a4b5c"
TMUX = shutil.which("tmux")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process checks")
# Ignores SIGTERM, so only the SIGKILL after the grace period ends it.
STUBBORN = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)\n"
POLITE = "import time\ntime.sleep(60)\n"


def executor(tmp_path: Path, **values: Any) -> tuple[SessionExecutor, Path]:
    root = tmp_path / "src"
    root.mkdir(exist_ok=True)
    config = make_config(tmp_path, allowed_roots=[str(root)], **values)
    return SessionExecutor(config), root


def fake_agent(
    folder: Path, cwd: Path, body: str = POLITE, name: str = "claude"
) -> subprocess.Popen[bytes]:
    """A process whose command line says ``claude`` (``python .../claude``), in ``cwd``."""
    script = folder / name
    script.write_text(body)
    proc = subprocess.Popen([sys.executable, str(script)], cwd=cwd)
    # Reaped as soon as it ends, as a human's session would be by its shell: a zombie
    # child of the test would still look alive to the agent.
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc


def iso_in(minutes: float) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def kill(ex: SessionExecutor, **params: Any) -> dict[str, Any]:
    # By default the session reported a moment ago: the test's processes started before that.
    params.setdefault("started_before", iso_in(1))
    return asyncio.run(ex.run(act("kill_session", session_id=SESSION, **params)))


def test_the_params_name_a_pane_or_a_pid() -> None:
    seen = "2026-11-28T11:59:00Z"
    parsed = protocol.parse_params(
        "kill_session",
        {"session_id": SESSION, "tmux_target": "%3", "pid": 99, "started_before": seen},
    )
    assert parsed == protocol.KillSession(
        session_id=SESSION,
        started_before=datetime(2026, 11, 28, 11, 59, tzinfo=UTC),
        tmux_target="%3",
        pid=99,
    )
    for bad in (
        {"session_id": SESSION, "started_before": seen},
        {"session_id": SESSION, "pid": 5},
        {"session_id": SESSION, "started_before": seen, "tmux_target": "main:1"},
        {"session_id": SESSION, "started_before": seen, "pid": 1},
        {"session_id": SESSION, "started_before": seen, "pid": True},
        {"session_id": SESSION, "started_before": seen, "pid": 5, "grace_s": 31},
    ):
        with pytest.raises(protocol.ProtocolError):
            protocol.parse_params("kill_session", bad)


@pytest.mark.parametrize(
    ("command", "agent"),
    [
        ("/usr/local/bin/claude --resume x", True),
        ("node /opt/lib/node_modules/@anthropic-ai/claude-code/claude", True),
        ("python3.12 /tmp/t/claude", True),
        ("omp.exe", True),
        ("vim claude", False),
        ("tail -f /home/u/claude", False),
        ("less /home/u/omp", False),
        ("", False),
    ],
)
def test_only_claude_or_omp_or_an_interpreter_running_them_counts(
    command: str, agent: bool
) -> None:
    assert guards.is_agent_command(command) is agent


def test_ps_elapsed_times_are_read() -> None:
    assert procs.parse_etime("05:07") == 307
    assert procs.parse_etime("01:00:01") == 3601
    assert procs.parse_etime("2-00:00:10") == 2 * 86_400 + 10
    assert procs.parse_etime("x-01:02") is None


@posix_only
def test_a_process_started_after_the_session_last_reported_is_refused(tmp_path: Path) -> None:
    # The pid was reused: the claude running under it now is someone else's.
    ex, root = executor(tmp_path)
    proc = fake_agent(tmp_path, root)
    try:
        assert error(kill(ex, pid=proc.pid, grace_s=0, started_before=iso_in(-60))) == "not_allowed"
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


def test_the_agent_says_it_can_kill(tmp_path: Path) -> None:
    ex, _ = executor(tmp_path)
    asyncio.run(ex.detect())
    assert ex.capabilities()["kill_session"] is True


@posix_only
def test_a_claude_under_the_roots_is_terminated(tmp_path: Path) -> None:
    ex, root = executor(tmp_path)
    proc = fake_agent(tmp_path, root)
    try:
        result = ok(kill(ex, pid=proc.pid, grace_s=5))
        assert result == {"session_id": SESSION, "killed": False}
        assert proc.wait(timeout=5) != 0
    finally:
        proc.kill()
        proc.wait()


@posix_only
def test_one_that_ignores_sigterm_is_killed_after_the_grace(tmp_path: Path) -> None:
    ex, root = executor(tmp_path)
    proc = fake_agent(tmp_path, root, STUBBORN)
    try:
        # Let it install its handler first.
        asyncio.run(asyncio.sleep(0.5))
        assert ok(kill(ex, pid=proc.pid, grace_s=1))["killed"] is True
        assert proc.wait(timeout=5) == -9
    finally:
        proc.kill()
        proc.wait()


@posix_only
def test_a_process_that_is_not_claude_is_refused(tmp_path: Path) -> None:
    ex, root = executor(tmp_path)
    proc = fake_agent(tmp_path, root, name="editor")
    try:
        assert error(kill(ex, pid=proc.pid, grace_s=0)) == "not_allowed"
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


@posix_only
def test_a_claude_outside_the_roots_is_refused(tmp_path: Path) -> None:
    ex, _ = executor(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    proc = fake_agent(tmp_path, elsewhere)
    try:
        assert error(kill(ex, pid=proc.pid, grace_s=0)) == "not_allowed"
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


def test_a_process_that_is_gone_has_exited(tmp_path: Path) -> None:
    ex, _ = executor(tmp_path)
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert ok(kill(ex, pid=proc.pid))["already_exited"] is True


# --- by tmux pane, on a private tmux server (never the user's own) -------------------------


@pytest.fixture
def private_tmux(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The default tmux server of a private TMUX_TMPDIR: what kill_session talks to."""
    if sys.platform == "win32" or TMUX is None:
        pytest.skip("needs tmux")
    socket_dir = tempfile.mkdtemp(prefix="bk-", dir="/tmp")
    monkeypatch.setenv("TMUX_TMPDIR", socket_dir)
    monkeypatch.delenv("TMUX", raising=False)
    yield [TMUX]
    subprocess.run([TMUX, "kill-server"], capture_output=True, timeout=10)
    shutil.rmtree(socket_dir, ignore_errors=True)


def new_pane(tmux: list[str], cwd: Path, *command: str) -> str:
    name = f"k-{uuid.uuid4().hex[:6]}"
    subprocess.run(
        [*tmux, "new-session", "-d", "-s", name, "-c", str(cwd), "--", *command], check=True
    )
    out = subprocess.run(
        [*tmux, "display-message", "-p", "-t", f"={name}:", "#{pane_id}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def pane_alive(tmux: list[str], pane: str) -> bool:
    out = subprocess.run([*tmux, "display-message", "-p", "-t", pane, "x"], capture_output=True)
    return out.returncode == 0


def test_a_pane_without_claude_is_refused(tmp_path: Path, private_tmux: list[str]) -> None:
    ex, root = executor(tmp_path, tmux_path=TMUX)
    pane = new_pane(private_tmux, root, sys.executable, "-c", "import time; time.sleep(60)")
    assert error(kill(ex, tmux_target=pane, grace_s=0)) == "not_allowed"
    assert pane_alive(private_tmux, pane)


def test_a_pane_reused_by_a_newer_claude_is_refused(
    tmp_path: Path, private_tmux: list[str]
) -> None:
    ex, root = executor(tmp_path, tmux_path=TMUX)
    (tmp_path / "claude").write_text(POLITE)
    pane = new_pane(private_tmux, root, sys.executable, str(tmp_path / "claude"))
    asyncio.run(asyncio.sleep(0.5))
    assert error(kill(ex, tmux_target=pane, grace_s=0, started_before=iso_in(-60))) == "not_allowed"
    assert pane_alive(private_tmux, pane)


def test_a_pane_running_claude_is_killed(tmp_path: Path, private_tmux: list[str]) -> None:
    ex, root = executor(tmp_path, tmux_path=TMUX)
    (tmp_path / "claude").write_text(STUBBORN)
    pane = new_pane(private_tmux, root, sys.executable, str(tmp_path / "claude"))
    asyncio.run(asyncio.sleep(0.5))
    assert ok(kill(ex, tmux_target=pane, grace_s=1))["killed"] is True
    assert not pane_alive(private_tmux, pane)


def test_a_gone_pane_has_exited(tmp_path: Path, private_tmux: list[str]) -> None:
    ex, _ = executor(tmp_path, tmux_path=TMUX)
    assert ok(kill(ex, tmux_target="%999"))["already_exited"] is True
    assert procs.IS_WINDOWS is False
