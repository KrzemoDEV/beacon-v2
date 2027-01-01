#!/usr/bin/env python3
"""Beacon reporter: turns Claude Code hook events into Beacon events.

Runs as a subprocess on every hook (including every tool call), so it is
standard library only, starts fast, and **never** fails or blocks the session
it reports on: on the `report` path every error is swallowed and the exit
code is always 0. So on the `waiting` path, which omp's extension runs while
its session is idle to learn whether an operator's reply waits for it, and on
the `wake-watch` path, the detached watcher that `report` starts so that an
idle Claude Code session gets such a reply at once (see beacon_wake.py).

Setup on a new machine (the panel's "Add machine" gives you this command):

    curl -fsSL https://beacon.example/install.sh | sh -s -- <enrollment token>

which downloads this file and runs:

    python3 beacon_reporter.py install --beacon-url URL --enroll-token TOKEN

`install` copies this script, beacon-hook.sh and beacon_wake.py into ~/.beacon,
trades the token for this machine's own credential, and adds one hook entry per
hook type to ~/.claude/settings.json without touching anything else in it.
`uninstall` removes exactly those entries, and stops the wake-up watcher.

`install --omp` (opt-in) also sets up omp (oh-my-pi): it keeps beacon-omp.ts in ~/.beacon, copies
it to <omp agent dir>/extensions/beacon.ts and adds a `beacon` MCP server to <omp agent
dir>/mcp.json. `uninstall` removes only what it can recognise as its own there.

Configuration (read from the environment; beacon-hook.sh sources ~/.beacon/env):

    BEACON_URL                  where Beacon is
    BEACON_MACHINE              the name to report as (default: hostname)
    BEACON_TOKEN_FILE           this machine's token (default: ~/.beacon/token)
    BEACON_INGEST_SECRET        alternative to a token: the server's shared
                                secret, used to sign a token per session
    BEACON_TIMEOUT              seconds to wait for Beacon (default 2)
    BEACON_TRANSCRIPT=1         also send the last few conversation turns on
                                the hooks where a human is likely to look
    BEACON_TOOL_RESULTS=1       also send one line of each command's output
                                and of each failure ("12 passed in 1.84s")
    BEACON_HOOK_CONTEXT=0       do not accept context from Beacon (default: on;
                                BEACON_LEDGER_DIGEST is an older name for it)
    BEACON_DIRECTIVES=1         accept task briefs from Beacon's board
    BEACON_PERMISSIONS=1        let Beacon auto-allow a permission prompt for
                                a tool the current task was granted
    BEACON_TOOL                 which agent this is (default: claude-code); the
                                extension that reports omp sessions sets omp
    BEACON_OMP_CONTEXT=0        omp only: do not accept context from Beacon
                                (default: on)
    BEACON_OMP_DIRECTIVES=1     omp only: accept task briefs from Beacon's board
                                (default: off; omp never gets permission answers)
    BEACON_GIT=0                do not send the git remote, branch and HEAD
                                (default: sent, so Beacon can group sessions
                                by repository)
    BEACON_TLS_ALLOW_LEGACY_CA=1  accept a private CA without keyUsage
                                (Python 3.13+ refuses those by default)

Kept compatible with Python 3.9 and with Beacon v1's event format.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import functools
import hashlib
import hmac
import json
import os
import platform
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HOME = Path.home()
DEFAULT_TARGET_DIR = HOME / ".beacon"
DEFAULT_SETTINGS = HOME / ".claude" / "settings.json"
HOOK_SCRIPT_NAME = "beacon-hook.sh"

BEACON_URL = os.environ.get("BEACON_URL", "http://127.0.0.1:8000")
MACHINE = os.environ.get("BEACON_MACHINE", "") or socket.gethostname()
TOKEN_FILE = Path(os.environ.get("BEACON_TOKEN_FILE", str(DEFAULT_TARGET_DIR / "token")))
INGEST_SECRET = os.environ.get("BEACON_INGEST_SECRET", "")
# HMAC tokens are minted and used within one hook run; five minutes covers
# clock skew between this machine and Beacon.
INGEST_TOKEN_TTL_SECONDS = 300
TRANSCRIPT_ENABLED = os.environ.get("BEACON_TRANSCRIPT", "") == "1"
TOOL_RESULTS_ENABLED = os.environ.get("BEACON_TOOL_RESULTS", "") == "1"
GIT_ENABLED = os.environ.get("BEACON_GIT", "1") != "0"
DEFAULT_TOOL = "claude-code"
# The server accepts any 1-64 character name; this is the subset the reporter will send.
TOOL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
CACHE_FILE = Path(os.environ.get("BEACON_CACHE_FILE", str(DEFAULT_TARGET_DIR / "cache.json")))
# Where beacon_wake.py remembers the sessions it may wake (0700; it holds their inbox tokens).
WAKE_RUN_DIR = DEFAULT_TARGET_DIR / "run"


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# Every hook waits for this, so it stays short: a slow Beacon must not slow
# down the session. Claude Code's own hook timeout (HOOK_TIMEOUT_SECONDS) is
# the hard limit above it.
REQUEST_TIMEOUT_SECONDS = _float_env("BEACON_TIMEOUT", 2.0)
HOOK_TIMEOUT_SECONDS = 10
# The exception: the SessionStart of a session Beacon started for a task. Beacon hands the brief
# out when it answers and does not send it again, so giving up early loses it. Below the hook's
# own limit (HOOK_TIMEOUT_SECONDS; omp's extension gives this hook as long).
TASK_START_TIMEOUT_SECONDS = 8.0
# `waiting` runs every few seconds while an omp session is idle and is killed
# by the extension soon after; a slow Beacon only means "ask again later", so
# it never waits longer than this, whatever BEACON_TIMEOUT says.
WAITING_TIMEOUT_SECONDS = 1.5

# Hook type -> status. Beacon derives the status from the hook name itself;
# this is sent too, for older servers. It is also the list of hooks that
# `install` wires up: one settings.json entry per key.
HOOK_STATUS = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PostToolUseFailure": "error",
    "Notification": "waiting",
    "PermissionRequest": "waiting",
    "Stop": "idle",
    "StopFailure": "error",
    "SessionEnd": "done",
}

# Hooks worth attaching conversation context to (when BEACON_TRANSCRIPT=1):
# the moments a human looks at the board. Not Pre/PostToolUse, which fire on
# every tool call.
TRANSCRIPT_HOOKS = frozenset(
    {"Stop", "StopFailure", "Notification", "PermissionRequest", "PostToolUseFailure"}
)
TRANSCRIPT_TAIL_BYTES = 256 * 1024
TRANSCRIPT_TURNS = 6
TRANSCRIPT_CHARS = 600


# --- report: the hot path ----------------------------------------------------


# Which field of a tool's input says what it is doing, most telling first: the first one that is
# present and non-empty wins. Only the input is ever used, never what the tool returned.
TOOL_DETAIL_KEYS = (
    "command",  # Bash
    "file_path",  # Read, Edit, Write
    "notebook_path",  # NotebookEdit
    "pattern",  # Grep, Glob
    "query",  # WebSearch
    "description",  # Task / Agent
)

# The longest message each hook sends. The server accepts up to 8000 characters per message
# (MESSAGE_LIMIT in backend/src/beacon/ingest/redaction.py); the finished answer is the one the
# board is read for, so it gets all of that.
TOOL_LIMIT = 1000
PROMPT_LIMIT = 2000
NOTIFICATION_LIMIT = 2000
STOP_LIMIT = 8000
CUT_MARKER = "…"


def clip(text: str, limit: int) -> str:
    """``text`` unchanged if it fits, else cut so that it ends in ``…`` and is still at most
    ``limit`` characters. The marker is part of the message, so the board can tell a cut message
    from a short one without knowing any limit."""
    return text if len(text) <= limit else text[: limit - 1] + CUT_MARKER


def build_message(hook_type: str, payload: dict[str, Any]) -> str | None:
    """A one-line description of what happened, for the board."""

    def tool_detail() -> str:
        tool_name = str(payload.get("tool_name") or "")
        tool_input = payload.get("tool_input") or {}
        detail = ""
        if isinstance(tool_input, dict):
            for key in TOOL_DETAIL_KEYS:
                if tool_input.get(key):
                    detail = str(tool_input[key])
                    break
        return clip(f"{tool_name}: {detail}", TOOL_LIMIT) if detail else tool_name

    if hook_type == "UserPromptSubmit":
        return clip(str(payload.get("prompt") or ""), PROMPT_LIMIT)
    # PostToolUse says the same as PreToolUse: the board shows the newest message, and once the
    # tool has finished that would otherwise be the bare tool name.
    if hook_type in ("PreToolUse", "PostToolUse", "PermissionRequest"):
        return tool_detail()
    if hook_type == "PostToolUseFailure":
        response = payload.get("tool_response")
        detail = response if isinstance(response, str) else json.dumps(response or {})
        return clip(f"{payload.get('tool_name', '')}: {detail}", TOOL_LIMIT)
    if hook_type == "Notification":
        message = payload.get("message")
        return clip(str(message), NOTIFICATION_LIMIT) if message is not None else None
    if hook_type == "Stop":
        return clip(str(payload.get("last_assistant_message") or ""), STOP_LIMIT)
    if hook_type == "StopFailure":
        return payload.get("error_type")
    return None


# --- step results (BEACON_TOOL_RESULTS=1) -------------------------------------
# One line of what a tool returned, so the board can show "12 passed in 1.84s" beside the step.
# Opt-in, because a tool's output can be anything, a file's contents included: only the last line
# that says something is sent, cut to RESULT_LIMIT, and only for a command (whose last line is
# usually its verdict) or a failure (whose last line is usually why). Beacon drops a result that
# looks like a credential, but the line does travel to the server first.

RESULT_HOOKS = frozenset({"PostToolUse", "PostToolUseFailure"})
# The line beside an `ask` step whose form a message closed (omp's `question_closed`). Beacon's
# own words, never a tool's output, so it is sent without BEACON_TOOL_RESULTS.
QUESTION_CLOSED = {
    "panel": "Question answered from the panel",
    "message": "Question closed by a message in the session",
}
COMMAND_TOOLS = frozenset({"Bash", "PowerShell"})
# Beacon keeps at most this much of a result (RESULT_LIMIT in beacon/ingest/redaction.py).
RESULT_LIMIT = 300
# Only the end of the output is looked at, however long it is: the last line is all that is needed.
RESULT_TAIL_CHARS = 64 * 1024
# And only the start of that line: a cleaned line only ever gets shorter, and RESULT_LIMIT of it
# is kept. Bounding it keeps the per-line work small whatever the output looks like.
LINE_SCAN_CHARS = 4 * RESULT_LIMIT
# Terminal escape sequences, which are not text: CSI (colours, cursor moves; 7-bit ESC [ or
# 8-bit 0x9b), string sequences (OSC window titles, DCS sixel images, APC, PM, SOS; ended by BEL,
# ESC \ or 0x9c, or at the end of the line) and two-character escapes. Each alternative's
# character sets are disjoint from what follows them, so a match never backtracks far.
ANSI_ESCAPE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[\]P^_X]|[\x90\x98\x9d\x9e\x9f])[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)?"
    r"|\x1b."
)
# A rule of ===== or ----- around a summary ("===== 12 passed in 1.84s =====").
RULE_CHARS = "=-_*#~"


def _output_text(response: Any) -> str | None:
    """What a tool printed: a plain string, or a command's stdout (its stderr when stdout says
    nothing). None for anything else: an image, a list of content blocks, structured data."""
    if isinstance(response, str):
        return response
    if isinstance(response, dict) and not response.get("isImage"):
        for key in ("stdout", "stderr"):
            value = response.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return None


def _plain(raw: str) -> str:
    """One line of output as plain text: whitespace (tabs, odd spaces) collapsed to one space,
    every other control, format or invisible character dropped (all Unicode categories starting
    with "C": bidi overrides, byte order marks, zero-width joiners, C1 controls...) and a rule of
    three or more ``=-_*#~`` at either end removed. Plain string methods only: no backtracking."""
    visible = "".join(
        char for char in raw if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    line = " ".join(visible.split())
    body = line.lstrip(RULE_CHARS)
    if len(line) - len(body) < 3:
        body = line
    end = body.rstrip(RULE_CHARS)
    if len(body) - len(end) >= 3:
        body = end
    return body.strip()


def last_line(text: str) -> str | None:
    """The last line of ``text`` that says something, as plain text cut to RESULT_LIMIT, or None.

    Escape sequences are removed first, then each line is cleaned by ``_plain``. Text with a
    NUL in it is binary, not output worth a line. Text that ends in the cut marker was cut by
    whoever handed it over (omp's extension keeps the start of a long output), so its last line
    is not the output's: nothing, rather than a line from the middle.
    """
    tail = text[-RESULT_TAIL_CHARS:]
    if "\x00" in tail or tail.rstrip().endswith(CUT_MARKER):
        return None
    # splitlines() also splits on "\r", so a progress bar gives its final state.
    for raw in reversed(ANSI_ESCAPE.sub("", tail).splitlines()):
        line = _plain(raw[:LINE_SCAN_CHARS])
        if line:
            # A line longer than what was read went on: marked as cut, like any clipped line.
            if len(raw) > LINE_SCAN_CHARS:
                return line[: RESULT_LIMIT - 1] + CUT_MARKER
            return clip(line, RESULT_LIMIT)
    return None


def build_result(hook_type: str, payload: dict[str, Any]) -> str | None:
    """One line of what the tool returned, for its step on the board, or None.

    Never raises: a result is a nicety, and the hook must not fail for it.
    """
    try:
        if hook_type == "PostToolUseFailure":
            # omp sends the failed tool's text as `tool_response`; Claude Code sends `error`.
            text = _output_text(payload.get("tool_response"))
            if text is None:
                error = payload.get("error")
                text = error if isinstance(error, str) else None
        elif hook_type == "PostToolUse" and payload.get("tool_name") in COMMAND_TOOLS:
            text = _output_text(payload.get("tool_response"))
        else:
            return None
        return last_line(text) if text is not None else None
    except Exception:
        return None


# --- the machine's OS, sent at enrollment and with every SessionStart ----------
# So the Machines page can say "macOS 15.1 arm64". Beacon writes it only when it changed, and
# only for an enrolled machine; SessionStart is rare enough that it costs nothing to repeat.

OS_RELEASE_FILES = (Path("/etc/os-release"), Path("/usr/lib/os-release"))
# Beacon keeps at most this much (OS_LIMIT and ARCH_LIMIT in backend/src/beacon/machines.py).
OS_LIMIT = 100
ARCH_LIMIT = 32


def parse_os_release(text: str) -> str | None:
    """``NAME VERSION_ID`` from an os-release file ("Ubuntu 24.04"), or ``PRETTY_NAME`` when it
    has no NAME, or None. The file is shell-like: values may be quoted."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if not sep or key.startswith("#"):
            continue
        try:
            fields[key] = " ".join(shlex.split(value))
        except ValueError:  # an unclosed quote
            continue
    name = fields.get("NAME")
    if name:
        version = fields.get("VERSION_ID")
        return f"{name} {version}" if version else name
    return fields.get("PRETTY_NAME") or None


def os_name(system: str | None = None, release_files: Any = OS_RELEASE_FILES) -> str | None:
    """The OS and its version: "macOS 15.1", "Ubuntu 24.04", else the kernel ("Linux 6.8.0")."""
    system = system or platform.system()
    if system == "Darwin":
        version = platform.mac_ver()[0]
        return f"macOS {version}" if version else "macOS"
    if system == "Linux":
        for path in release_files:
            try:
                name = parse_os_release(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if name:
                return name
    return f"{system} {platform.release()}".strip() or None


def platform_fields() -> dict[str, str]:
    """``os`` and ``arch`` for an enrollment or an event, leaving out whatever is unknown.
    Never raises: each is looked up on its own, and a failure only leaves it out."""
    fields: dict[str, str] = {}
    with contextlib.suppress(Exception):
        name = os_name()
        if name:
            fields["os"] = clip(name, OS_LIMIT)
    with contextlib.suppress(Exception):
        arch = platform.machine()
        if arch:
            fields["arch"] = clip(arch, ARCH_LIMIT)
    return fields


def _turn_text(message: dict[str, Any]) -> str:
    """The prose of one transcript message; tool calls and results are dropped."""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts = [
        str(block.get("text", ""))
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return "\n".join(p for p in parts if p).strip()


def read_transcript(path: str | None) -> list[dict[str, str]] | None:
    """The last few prose turns of a Claude Code or omp transcript (JSONL), or None.

    Claude Code writes ``{"type": "user" | "assistant", "message": {...}}``; omp writes
    ``{"type": "message", "message": {"role": ...}}`` and also uses the role ``toolResult``,
    which is not a turn.

    Only the tail of the file is read: transcripts reach several megabytes.
    """
    if not path:
        return None
    try:
        file = Path(path)
        size = file.stat().st_size
        with file.open("rb") as handle:
            if size > TRANSCRIPT_TAIL_BYTES:
                handle.seek(size - TRANSCRIPT_TAIL_BYTES)
                handle.readline()  # discard the partial line we landed in
            raw = handle.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return None

    turns: list[dict[str, str]] = []
    for line in raw.splitlines():
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):  # deep nesting raises RecursionError
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant", "message"):
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or entry["type"])
        if role not in ("user", "assistant"):
            continue
        text = _turn_text(message)
        if text:
            turns.append({"role": role, "text": text[:TRANSCRIPT_CHARS]})
    return turns[-TRANSCRIPT_TURNS:] or None


def tmux_capture() -> dict[str, str] | None:
    """The last lines of this session's tmux pane, if it runs in tmux."""
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return None
    try:
        out = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", pane, "-S", "-20"],
            capture_output=True,
            text=True,
            timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return {"target": pane, "capture": out.stdout[-2000:]}


# --- git context -------------------------------------------------------------
#
# Beacon groups sessions by repository, so every event carries the repo's
# remote URL, and the hooks a human looks at also carry the branch and HEAD.
# This runs on *every* hook, including every tool call, so it must be cheap:
# each git call is capped at 300 ms and the answers are cached per working
# directory in ~/.beacon/cache.json (the remote for 10 minutes, branch and
# HEAD for 30 seconds). "Not a git repository" is cached too, or a session
# outside a repo would run git on every single tool call.

GIT_TIMEOUT_SECONDS = 0.3
REMOTE_TTL_SECONDS = 600
HEAD_TTL_SECONDS = 30
GIT_HEAD_HOOKS = frozenset(["SessionStart", "UserPromptSubmit", "Stop"])
CACHE_MAX_ENTRIES = 200


def run_git(cwd: str, *args: str) -> str | None:
    """One git command's trimmed output, or None on any failure: no git
    binary, not a repository, no such remote, or slower than the cap."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def strip_userinfo(url: str | None) -> str | None:
    """The URL without a user or password: ``https://user:token@host/x``
    becomes ``https://host/x``. The token would otherwise be sent to Beacon
    and written to the cache. scp-like remotes (``git@host:x``) carry only
    a user name, never a secret, and are returned unchanged."""
    if not url or "://" not in url:
        return url
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port  # raises ValueError for a malformed port
    except ValueError:
        return None
    if parts.username is None and parts.password is None:
        return url
    host = parts.hostname or ""
    if ":" in host:  # an IPv6 address needs its brackets back
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def load_cache(path: Path) -> dict[str, Any]:
    """The cache, or an empty one if it is missing or unreadable. A corrupt
    cache only costs a few git calls, never an error."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(path: Path, cache: dict[str, Any]) -> None:
    if len(cache) > CACHE_MAX_ENTRIES:
        # Keep the directories used most recently.
        newest = sorted(cache.items(), key=lambda item: _number(item[1], "remote_at"), reverse=True)
        cache = dict(newest[:CACHE_MAX_ENTRIES])
    # contextlib.suppress(X): "run this block, and if it raises X, carry on".
    # A read-only home only means no cache.
    with contextlib.suppress(OSError):
        write_private(path, json.dumps(cache, sort_keys=True))


def _number(entry: Any, key: str) -> float:
    value = entry.get(key) if isinstance(entry, dict) else None
    return float(value) if isinstance(value, (int, float)) else 0.0


def git_info(
    cwd: str | None, hook_type: str, now: float | None = None, cache_path: Path = CACHE_FILE
) -> dict[str, str]:
    """``git_remote`` / ``git_branch`` / ``git_head`` for this event, leaving
    out whatever is unknown. Never raises for git or cache problems."""
    if not cwd:
        return {}
    now = time.time() if now is None else now
    cache = load_cache(cache_path)
    entry = cache.get(cwd)
    if not isinstance(entry, dict):
        entry = {}
    dirty = False

    if now - _number(entry, "remote_at") >= REMOTE_TTL_SECONDS:
        entry["remote"] = strip_userinfo(run_git(cwd, "remote", "get-url", "origin"))
        entry["remote_at"] = now
        dirty = True

    if (
        hook_type in GIT_HEAD_HOOKS
        and entry.get("remote")
        and now - _number(entry, "head_at") >= HEAD_TTL_SECONDS
    ):
        entry["branch"] = run_git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
        entry["head"] = run_git(cwd, "rev-parse", "--short", "HEAD")
        entry["head_at"] = now
        dirty = True

    if dirty:
        cache[cwd] = entry
        save_cache(cache_path, cache)

    info: dict[str, str] = {}
    for key, field in (("remote", "git_remote"), ("branch", "git_branch"), ("head", "git_head")):
        value = entry.get(key)
        if isinstance(value, str) and value:
            info[field] = value
    return info


def mint_ingest_token(machine: str, session_id: str, secret: str, now: float | None = None) -> str:
    """A token valid only for this machine's `session_id`, for five minutes.

    A copy of Beacon's `beacon/ingest/hmac_tokens.py` (this file cannot import
    Beacon). Both must stay byte-identical; Beacon's test suite checks it.
    """
    expires_at = int(time.time() if now is None else now) + INGEST_TOKEN_TTL_SECONDS
    raw = f"{machine}|{session_id}|{expires_at}".encode()
    payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"v1.{payload}.{signature}"


def tls_context() -> Any:
    """None (urllib's defaults) unless BEACON_TLS_ALLOW_LEGACY_CA=1.

    That flag clears only VERIFY_X509_STRICT, which Python 3.13 turned on by
    default and which rejects a CA certificate without a keyUsage extension,
    common for older self-made CAs. The chain and hostname are still checked.
    """
    if os.environ.get("BEACON_TLS_ALLOW_LEGACY_CA", "") not in ("1", "true", "yes"):
        return None
    import ssl

    context = ssl.create_default_context()
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def _request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> tuple[int, bytes]:
    headers = {"Content-Type": "application/json", **(extra_headers or {})}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    # nosemgrep: dynamic-urllib-use-detected -- configured Beacon server URL
    with urllib.request.urlopen(
        request, timeout=timeout or REQUEST_TIMEOUT_SECONDS, context=tls_context()
    ) as response:
        return response.status, response.read()


def credential(session_id: str) -> str | None:
    """The token to send for ``session_id``, or None when there is none.

    The machine's own token is preferred; the shared secret is for machines
    set up the Beacon v1 way, and signs a token for this one session.
    """
    if TOKEN_FILE.is_file():
        return TOKEN_FILE.read_text().strip()
    if INGEST_SECRET:
        return mint_ingest_token(MACHINE, session_id, INGEST_SECRET)
    return None


def reporting_tool(env: Any = None) -> str:
    """The agent this run reports for: ``BEACON_TOOL`` if it is a valid name, else Claude Code."""
    env = os.environ if env is None else env
    name = env.get("BEACON_TOOL") or ""
    return name if TOOL_NAME.fullmatch(name) else DEFAULT_TOOL


# An agent that cannot run a hook script at the moment of the event (omp's extension queues them)
# may say when the event happened. The value is untrusted, so only a plausible one is used.
TIMESTAMP_MAX_AHEAD = timedelta(hours=24)
TIMESTAMP_MAX_AGE = timedelta(days=7)


def event_timestamp(payload: dict[str, Any], now: datetime | None = None) -> str:
    """``beacon_timestamp`` from the payload as an ISO-8601 UTC string when it is a valid,
    timezone-aware datetime within the last 7 days and the next 24 hours; otherwise now."""
    now = now or datetime.now(timezone.utc)
    value = payload.get("beacon_timestamp")
    if isinstance(value, str):
        # Python 3.9's fromisoformat does not know the "Z" suffix that JavaScript writes.
        text = value.strip()
        if text[-1:] in ("Z", "z"):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
            if moment.tzinfo is not None and moment.utcoffset() is not None:
                moment = moment.astimezone(timezone.utc)
                if now - TIMESTAMP_MAX_AGE <= moment <= now + TIMESTAMP_MAX_AHEAD:
                    return moment.isoformat()
        except (ValueError, OverflowError):
            pass
    return now.isoformat()


def hook_agent_pid() -> int | None:
    """The agent process (claude, omp) this hook runs for, as beacon-hook.sh passes it on."""
    # isascii(): isdigit() also accepts digits int() cannot read, like "²".
    pid_text = os.environ.get("BEACON_AGENT_PID", "")
    valid = pid_text.isascii() and pid_text.isdigit() and 1 < int(pid_text) < 2**31
    return int(pid_text) if valid else None


def build_event(hook_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    cwd = payload.get("cwd")
    event: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "machine": MACHINE,
        "tool": reporting_tool(),
        "session_id": str(payload.get("session_id") or "unknown"),
        "project": Path(cwd).name if cwd else None,
        "cwd": cwd,
        "hook_event_name": hook_type,
        "status": HOOK_STATUS[hook_type],
        "tool_name": payload.get("tool_name") if hook_type == "PermissionRequest" else None,
        "message": build_message(hook_type, payload),
        "permission_mode": payload.get("permission_mode"),
        "timestamp": event_timestamp(payload),
    }
    if hook_type == "Stop":
        # True when this Stop follows a Stop hook that already kept the
        # session going; Beacon uses it to avoid continuation loops.
        event["stop_hook_active"] = payload.get("stop_hook_active") is True
    # omp's `ask` form as questions and options, so the panel can show them as
    # controls. Beacon bounds and redacts it; the message stays the summary.
    if hook_type == "Notification" and isinstance(payload.get("question_form"), dict):
        event["question_form"] = payload["question_form"]
    if hook_type == "SessionStart":
        event.update(platform_fields())
        # "compact" can come in the middle of a turn: Beacon then keeps the session's status.
        source = payload.get("source")
        if isinstance(source, str):
            event["session_source"] = source[:64]
    if GIT_ENABLED:
        # Git context is a nicety; on any surprise the event goes out without it.
        with contextlib.suppress(Exception):
            event.update(git_info(cwd, hook_type))
    tmux = tmux_capture()
    if tmux:
        event["tmux"] = tmux
    # Where Beacon's machine agent finds the session to end it when it is archived.
    agent_pid = hook_agent_pid()
    if agent_pid is not None:
        event["pid"] = agent_pid
    if TRANSCRIPT_ENABLED and hook_type in TRANSCRIPT_HOOKS:
        transcript = read_transcript(payload.get("transcript_path"))
        if transcript:
            event["transcript"] = transcript
    if TOOL_RESULTS_ENABLED and hook_type in RESULT_HOOKS:
        result = build_result(hook_type, payload)
        if result:
            event["result"] = result
    closed = payload.get("question_closed")
    if hook_type == "PostToolUse" and isinstance(closed, str) and closed in QUESTION_CLOSED:
        event["result"] = QUESTION_CLOSED[closed]
    return event


# --- hook output: the one thing this script prints on the report path -------
#
# Beacon may answer an event with JSON for Claude Code (a task brief, a note,
# a permission decision). Claude Code acts on whatever a hook prints, so this
# is the last line of defence: the answer is checked against an allowlist of
# exact shapes, and anything else, for any reason, prints nothing. Printing
# nothing is always safe: Claude Code carries on as if Beacon did not exist.

CONTEXT_HOOKS = frozenset(["SessionStart", "UserPromptSubmit", "Stop"])
MAX_CONTEXT_CHARS = 10_000
ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow"},
    }
}


def _switch(env: Any, name: str, default: bool) -> bool:
    value = env.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def started_for_task(env: Any, session_id: Any) -> bool:
    """Whether Beacon's agent started the session ``session_id`` for a task."""
    if not isinstance(session_id, str) or session_id == "":
        return False
    return env.get("BEACON_TASK_SESSION") == session_id


def capabilities(env: Any = None, session_id: Any = None) -> list[str]:
    """What this machine lets Beacon do, from ~/.beacon/env.

    A session Beacon's agent started for a task has ``BEACON_TASK_SESSION`` set to its own
    id: for that session (``session_id``) ``directives`` is on, so its brief reaches it. Bound
    to the id, which a repository's settings cannot know in advance.

    ``context`` (notes and digests: text only) is on unless turned off;
    ``directives`` and ``permissions`` change what a session does, so they
    stay off until this machine's owner turns them on.

    omp has switches of its own (``BEACON_OMP_CONTEXT``, ``BEACON_OMP_DIRECTIVES``) because
    ~/.beacon/env holds Claude Code's; omp never gets ``permissions``, it keeps its own
    approval modes.
    """
    env = os.environ if env is None else env
    caps = []
    for_task = started_for_task(env, session_id)
    if reporting_tool(env) == "omp":
        if _switch(env, "BEACON_OMP_CONTEXT", True):
            caps.append("context")
        if for_task or _switch(env, "BEACON_OMP_DIRECTIVES", False):
            caps.append("directives")
        return caps
    legacy = _switch(env, "BEACON_LEDGER_DIGEST", True)
    if _switch(env, "BEACON_HOOK_CONTEXT", legacy):
        caps.append("context")
    if for_task or _switch(env, "BEACON_DIRECTIVES", False):
        caps.append("directives")
    if _switch(env, "BEACON_PERMISSIONS", False):
        caps.append("permissions")
    return caps


def checked_output(
    hook_type: str, payload: dict[str, Any], answer: Any, caps: list[str]
) -> dict[str, Any] | None:
    """The ``hook_output`` from Beacon's answer if it is exactly an allowed
    shape for this hook, else None.

    Every check is a refusal looking for a reason to fire (v1's stance).
    ``json.loads`` gives back arbitrary JSON, so each value is re-checked
    with ``isinstance`` before it is trusted.
    """
    if not isinstance(answer, dict) or not set(answer.keys()) <= {"hook_output", "granted_tool"}:
        return None
    output = answer.get("hook_output")
    if not isinstance(output, dict):
        return None

    if hook_type == "PermissionRequest":
        # Exactly "allow", nothing more: `updatedInput` would rewrite the
        # command and `updatedPermissions` would write lasting allow rules.
        if "permissions" not in caps or output != ALLOW:
            return None
        # Claude Code's answer names no tool, so Beacon says which tool it is
        # granting beside it; a grant for Edit can never approve a Bash call.
        granted = answer.get("granted_tool")
        asked = payload.get("tool_name")
        if not isinstance(granted, str) or not isinstance(asked, str) or granted != asked:
            return None
        return output

    # Context: text for the session, on the hooks that accept it. Either
    # local switch admits text (a brief is text too); the server decides
    # which contributors ran from the same header.
    if "context" not in caps and "directives" not in caps:
        return None
    if hook_type not in CONTEXT_HOOKS or "granted_tool" in answer:
        return None
    if set(output.keys()) != {"hookSpecificOutput"}:
        return None
    specific = output["hookSpecificOutput"]
    if not isinstance(specific, dict) or set(specific.keys()) != {
        "hookEventName",
        "additionalContext",
    }:
        return None
    text = specific["additionalContext"]
    if specific["hookEventName"] != hook_type or not isinstance(text, str):
        return None
    if not text or len(text) > MAX_CONTEXT_CHARS:
        return None
    return output


def send_event(args: argparse.Namespace, payload: dict[str, Any]) -> bool:
    """Report the hook to Beacon; True when Beacon's answer was printed for Claude Code."""
    event = build_event(args.hook_type, payload)
    token = credential(event["session_id"])
    if token is None:
        return False  # no credential at all: nothing to do

    caps = capabilities(session_id=event["session_id"])
    # Asking for an answer only when this machine will act on one: Beacon
    # claims a task brief when it answers, so a brief sent to a reporter that
    # then drops it would be lost.
    headers = {"X-Beacon-Hook-Output": ",".join(caps)} if caps else None
    timeout = None
    if args.hook_type == "SessionStart" and started_for_task(os.environ, event["session_id"]):
        timeout = max(REQUEST_TIMEOUT_SECONDS, TASK_START_TIMEOUT_SECONDS)
    url = f"{args.beacon_url.rstrip('/')}/events"
    status, body = _request("POST", url, event, token, headers, timeout)
    if status != 200:
        return False  # 204: nothing to say, the common case

    try:
        output = checked_output(args.hook_type, payload, json.loads(body), caps)
    except ValueError:
        return False
    if output is None:
        return False
    # The only write to stdout on this path: Claude Code reads it as the
    # hook's answer, so nothing else may ever be printed here.
    print(json.dumps(output))
    return True


def cmd_report(args: argparse.Namespace) -> None:
    if args.hook_type not in HOOK_STATUS:
        return  # a hook Beacon does not track
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(payload, dict):
        return

    # The wake-up watcher must learn at once that a session got busy, but that it is idle only
    # after this hook's own answer: a Stop's answer may bring the reply itself, or go on with
    # the turn.
    wake = wake_module()
    late = wake is not None and args.hook_type in wake.IDLE_HOOKS
    if not late:
        note_for_wake(wake, args, payload, continues=False)
    printed = False
    try:
        printed = send_event(args, payload)
    finally:
        if late:
            note_for_wake(wake, args, payload, continues=printed)


# --- wake-up: an idle Claude Code session gets a waiting reply at once ----------
# The logic lives in beacon_wake.py; this is the glue: which sessions qualify, and where the
# watcher's questions go (`beacon-hook.sh @waiting`: the `waiting` logic below, never a copy).


def wake_module() -> Any:
    """beacon_wake, or None: an install from before it, or a system without fcntl (Windows)."""
    try:
        import fcntl  # noqa: F401 (only whether it exists)

        import beacon_wake
    except ImportError:
        return None
    return beacon_wake


def note_for_wake(
    wake: Any, args: argparse.Namespace, payload: dict[str, Any], continues: bool
) -> None:
    """Tell beacon_wake what this hook says about its session, and start the watcher when the
    session is now idle. Never fails the hook: any error only means no wake-up."""
    if wake is None:
        return
    with contextlib.suppress(Exception):
        agent_pid = hook_agent_pid()
        wanted = reporting_tool() == DEFAULT_TOOL and "directives" in capabilities(
            session_id=payload.get("session_id")
        )
        idle = wake.note_hook(
            WAKE_RUN_DIR,
            args.hook_type,
            payload,
            os.environ,
            wanted=wanted,
            agent_pid=agent_pid,
            continues=continues,
        )
        if idle:
            argv = [sys.executable, str(Path(__file__).resolve()), "wake-watch"]
            wake.ensure_watcher(WAKE_RUN_DIR, argv, os.environ)  # it keeps an allowlist only


def cmd_wake_watch(args: argparse.Namespace) -> None:
    """The detached watcher `report` starts; runs until no session needs it."""
    wake = wake_module()
    if wake is None:
        return
    hook = Path(__file__).resolve().parent / HOOK_SCRIPT_NAME

    def waiting(session_id: str) -> list[str]:
        return list(wake.ask_hook(hook, session_id, os.environ))

    wake.watch(WAKE_RUN_DIR, waiting)


# --- waiting: has the operator replied to this idle session? -----------------
# An idle session reports no hooks, so a reply waits for whatever the user types
# next. omp's extension asks this while its session is idle and, when a reply
# waits, starts a turn whose UserPromptSubmit hook brings the reply in the usual
# way. Beacon answers with reply ids only, never their text.

MAX_SESSION_ID = 200  # Beacon's own bound
MAX_WAITING = 10  # Beacon never names more
REPLY_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# A real answer is ten short ids; anything longer is not Beacon's answer.
MAX_WAITING_ANSWER_BYTES = 64 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect (urllib then raises HTTPError): following one
    would send this machine's token on to wherever it points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _fetch_waiting(url: str, token: str) -> bytes | None:
    """The body of Beacon's 200 answer, or None for any other status and
    for a body longer than any real answer. Raises on network errors."""
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=tls_context()), _NoRedirect()
    )
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    timeout = min(REQUEST_TIMEOUT_SECONDS, WAITING_TIMEOUT_SECONDS)
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            return None
        # One byte past the limit tells "too long" from "exactly the limit".
        body: bytes = response.read(MAX_WAITING_ANSWER_BYTES + 1)
    return body if len(body) <= MAX_WAITING_ANSWER_BYTES else None


def checked_waiting(answer: Any) -> list[str]:
    """The reply ids in Beacon's answer if it has exactly the expected shape, else []."""
    if not isinstance(answer, dict) or set(answer.keys()) != {"message_ids"}:
        return []
    ids = answer["message_ids"]
    if not isinstance(ids, list) or len(ids) > MAX_WAITING:
        return []
    if not all(isinstance(i, str) and REPLY_ID.fullmatch(i) for i in ids):
        return []
    return ids


def waiting_replies(beacon_url: str, payload: Any) -> list[str]:
    """Ids of the operator's replies waiting for the session in ``payload``.

    [] without asking when this machine does not accept directives (the
    session's hooks would not carry the reply), when the session id is
    unusable, or when there is no credential.
    """
    session_id = payload.get("session_id") if isinstance(payload, dict) else None
    if "directives" not in capabilities(session_id=session_id):
        return []
    if not isinstance(session_id, str) or not 0 < len(session_id) <= MAX_SESSION_ID:
        return []
    token = credential(session_id)
    if token is None:
        return []
    url = "{}/api/sessions/{}/waiting-replies?{}".format(
        beacon_url.rstrip("/"),
        urllib.parse.quote(session_id, safe=""),
        urllib.parse.urlencode({"machine": MACHINE}),
    )
    body = _fetch_waiting(url, token)
    if body is None:
        return []
    return checked_waiting(json.loads(body))


def print_waiting(ids: list[str]) -> None:
    # The only write to stdout on this path, always exactly one line.
    print(json.dumps({"waiting": ids}))


def cmd_waiting(args: argparse.Namespace) -> None:
    """Read ``{"session_id": ...}`` from stdin and print ``{"waiting": [ids]}``."""
    try:
        ids = waiting_replies(args.beacon_url, json.load(sys.stdin))
    except Exception:
        # Beacon down or refusing (urllib raises on 4xx/5xx), a bad answer, a
        # broken stdin: the extension only needs to know nothing is waiting.
        ids = []
    print_waiting(ids)


def cmd_mcp_headers(args: argparse.Namespace) -> None:
    """Print this machine's auth header as JSON, for Claude Code's MCP
    ``headersHelper``. The token stays in ~/.beacon/token (mode 0600)
    instead of being copied into ~/.claude.json."""
    if not TOKEN_FILE.is_file():
        raise InstallError(f"no machine token at {TOKEN_FILE}; enroll this machine first")
    token = TOKEN_FILE.read_text().strip()
    print(json.dumps({"Authorization": f"Bearer {token}"}))


# --- setup failures and private files (beacon_install.py uses them too) -------


class InstallError(Exception):
    """Setup failed in a way the user must see."""


def write_atomic(path: Path, text: str, mode: int) -> None:
    """Write to a temp file, fsync, rename: an interrupted run leaves the old
    file or the new one, never half of one (Claude Code would not start).

    ``mode`` is for a new file; an existing one keeps its own (the user's
    settings.json). On Windows, where a mode means nothing, the file gets its
    folder's ACL: a file that holds a credential goes through ``write_private``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        mode = path.stat().st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    _write_and_rename(fd, Path(tmp_name), path, text, mode)


def write_private(path: Path, text: str) -> None:
    """``write_atomic`` for a file that holds a credential: only this user may
    open it (``private_file``), from the moment the temp file exists, even when
    an older install left the file it replaces readable by others. The rename
    keeps the temp file's permissions, not those of the file it replaces."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    _write_and_rename(private_file(tmp), tmp, path, text, 0o600)


def _write_and_rename(fd: int, tmp: Path, path: Path, text: str, mode: int) -> None:
    """Write ``text`` through ``fd`` (open on ``tmp``), fsync, then rename ``tmp`` to ``path``."""
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def private_file(path: Path) -> int:
    """A new file only this user may open, from the moment it exists: its
    descriptor, open for writing (``FileExistsError`` if ``path`` exists).
    POSIX: mode 0600. Windows: the private ACL described below."""
    if sys.platform == "win32":
        return _windows_private_file(path)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def private_dir(path: Path) -> None:
    """``mkdir -p path``, then only this user may open ``path``, even if it
    existed (it holds the token): mode 0700, or on Windows the private ACL,
    which what is inside it inherits. Its parents are left as they are."""
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        _windows_private_dir(path)
    else:
        path.chmod(0o700)


# --- Windows: private by ACL ----------------------------------------------------
#
# On Windows a mode means nothing (os.chmod only sets the read-only bit) and a new file takes its
# folder's ACL, which may let other users in. So a private file is created with an ACL of its own,
# written in SDDL (Windows' text form for it) as D:P(A;;FA;;;<user SID>)(A;;FA;;;SY):
#   P             protected: nothing is inherited from the folder, whatever the folder grants;
#   <user SID>    full access for the user this runs as (the SID in the process token);
#   SY            full access for SYSTEM, the OS itself (backup, antivirus and the search indexer
#                 run as it). Every user profile grants it, and its privileges pass any ACL
#                 anyway: leaving it out would protect nothing and only break those.
# Administrators are not let in: the hooks run as the user and nothing needs them; one who must
# look has to take ownership first. A directory's entries also carry OICI (object and container
# inherit), so what is created in it, or was already there and inherits, gets the same two.
# ctypes is standard library, and is loaded only here: never on the hook's POSIX path.

_WINDOWS_FILE_ACL = "D:P(A;;FA;;;{user})(A;;FA;;;SY)"
_WINDOWS_DIR_ACL = "D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)"


@functools.cache
def _win32() -> Any:
    """kernel32, advapi32 and SECURITY_ATTRIBUTES, with every prototype used here declared
    (without them ctypes passes C ints, which cuts 64-bit handles and pointers in half)."""
    import ctypes
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", wintypes.LPVOID),
            ("bInheritHandle", wintypes.BOOL),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    handle, dword, boolean, pvoid = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPVOID
    out = ctypes.POINTER(wintypes.LPVOID)
    prototypes = [
        (kernel32, "GetCurrentProcess", handle, []),
        (kernel32, "CloseHandle", boolean, [handle]),
        (kernel32, "LocalFree", pvoid, [pvoid]),
        (
            kernel32,
            "CreateFileW",
            handle,
            [
                wintypes.LPCWSTR,
                dword,
                dword,
                ctypes.POINTER(SecurityAttributes),
                dword,
                dword,
                handle,
            ],
        ),
        (advapi32, "OpenProcessToken", boolean, [handle, dword, ctypes.POINTER(handle)]),
        (
            advapi32,
            "GetTokenInformation",
            boolean,
            [handle, ctypes.c_int, pvoid, dword, ctypes.POINTER(dword)],
        ),
        (advapi32, "ConvertSidToStringSidW", boolean, [pvoid, out]),
        (
            advapi32,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            boolean,
            [wintypes.LPCWSTR, dword, out, pvoid],
        ),
        (
            advapi32,
            "GetSecurityDescriptorDacl",
            boolean,
            [pvoid, ctypes.POINTER(boolean), out, ctypes.POINTER(boolean)],
        ),
        (
            advapi32,
            "SetNamedSecurityInfoW",
            dword,
            [wintypes.LPWSTR, ctypes.c_int, dword, pvoid, pvoid, pvoid, pvoid],
        ),
    ]
    for dll, name, restype, argtypes in prototypes:
        function = getattr(dll, name)
        function.restype = restype
        function.argtypes = argtypes
    return kernel32, advapi32, SecurityAttributes


def _windows_error(path: Path | None = None, code: int | None = None) -> OSError:
    """A Win32 error (by default the last one) as the OSError subclass Python would raise
    (``FileExistsError`` for ERROR_FILE_EXISTS, and so on)."""
    import ctypes

    if code is None:
        code = ctypes.get_last_error()
    message = ctypes.FormatError(code)
    return OSError(None, message, None if path is None else str(path), code)


@functools.cache
def _windows_user_sid() -> str:
    """The SID of the user this process runs as, ``S-1-5-21-...``."""
    import ctypes
    from ctypes import wintypes

    kernel32, advapi32, _ = _win32()
    token = wintypes.HANDLE()
    token_query, token_user = 0x8, 1
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)
    ):
        raise _windows_error()
    try:
        size = wintypes.DWORD()
        # The first call only says how big TOKEN_USER is.
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, token_user, buffer, size, ctypes.byref(size)):
            raise _windows_error()
    finally:
        kernel32.CloseHandle(token)
    # TOKEN_USER starts with a pointer to the SID, which lies in ``buffer``.
    sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
    text = ctypes.c_void_p()
    if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise _windows_error()
    try:
        return ctypes.wstring_at(text.value)
    finally:
        kernel32.LocalFree(text)


@contextlib.contextmanager
def _windows_descriptor(sddl: str) -> Iterator[Any]:
    """The security descriptor ``sddl`` describes, for this user; freed afterwards."""
    import ctypes

    kernel32, advapi32, _ = _win32()
    descriptor = ctypes.c_void_p()
    sddl_revision_1 = 1
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl.format(user=_windows_user_sid()), sddl_revision_1, ctypes.byref(descriptor), None
    ):
        raise _windows_error()
    try:
        yield descriptor
    finally:
        kernel32.LocalFree(descriptor)


def _windows_private_file(path: Path) -> int:
    """``private_file`` on Windows: created with the private ACL (CreateFileW's
    SECURITY_ATTRIBUTES), so it never exists with any other."""
    import ctypes
    import msvcrt

    kernel32, _, security_attributes = _win32()
    generic_write, share_read_write, create_new, attribute_normal = 0x40000000, 0x3, 1, 0x80
    with _windows_descriptor(_WINDOWS_FILE_ACL) as descriptor:
        # bInheritHandle False: child processes do not get the handle.
        attributes = security_attributes(
            ctypes.sizeof(security_attributes), descriptor.value, False
        )
        handle = kernel32.CreateFileW(
            str(path),
            generic_write,
            share_read_write,  # shared as Python's own open() shares
            ctypes.byref(attributes),
            create_new,  # fails if it exists
            attribute_normal,
            None,
        )
        # Read the error now: freeing the descriptor may overwrite it.
        if handle == ctypes.c_void_p(-1).value:  # INVALID_HANDLE_VALUE
            raise _windows_error(path)
    try:
        return msvcrt.open_osfhandle(handle, 0)
    except BaseException:
        kernel32.CloseHandle(handle)
        raise


def _windows_private_dir(path: Path) -> None:
    """``private_dir`` on Windows: the private ACL, protected, set on the directory. Windows
    passes it on to what inside inherits (an older install's files); a file with an ACL of its
    own (the token) keeps it."""
    import ctypes
    from ctypes import wintypes

    _, advapi32, _ = _win32()
    se_file_object = 1
    dacl_security_information, protected_dacl_security_information = 0x4, 0x80000000
    with _windows_descriptor(_WINDOWS_DIR_ACL) as descriptor:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not advapi32.GetSecurityDescriptorDacl(
            descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
        ):
            raise _windows_error(path)
        # This one returns its error code instead of setting the last error.
        code = advapi32.SetNamedSecurityInfoW(
            str(path),
            se_file_object,
            dacl_security_information | protected_dacl_security_information,
            None,
            None,
            dacl,
            None,
        )
    if code:
        raise _windows_error(path, code)


# --- install / uninstall: in beacon_install.py ---------------------------------


def _installer() -> Any:
    """beacon_install, loaded only for the one-time setup: the hook's hot path never pays for it."""
    import beacon_install

    return beacon_install


def cmd_install(args: argparse.Namespace) -> None:
    _installer().cmd_install(args)


def cmd_uninstall(args: argparse.Namespace) -> None:
    _installer().cmd_uninstall(args)


def main() -> None:
    parser = argparse.ArgumentParser(description="Beacon reporter for Claude Code hooks")
    parser.add_argument("--beacon-url", default=BEACON_URL)
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report", help="report one hook event read from stdin")
    # No `choices=`: argparse would exit 2 on an unknown hook type, and exit 2
    # from a hook tells Claude Code to block the tool call.
    report.add_argument("--hook-type", required=True)
    report.set_defaults(func=cmd_report)

    install = sub.add_parser("install", help="install and wire into Claude Code")
    install.add_argument("--beacon-url", required=True)
    install.add_argument("--enroll-token", required=True, help="from the panel's Machines page")
    install.add_argument("--machine", help="name to report as (default: hostname)")
    install.add_argument("--settings", default=str(DEFAULT_SETTINGS))
    install.add_argument("--target-dir", default=str(DEFAULT_TARGET_DIR))
    install.add_argument(
        "--omp",
        action="store_true",
        help="also set up omp (oh-my-pi): its extension and Beacon's MCP server",
    )
    install.add_argument(
        "--omp-dir",
        help="omp's agent directory (default: omp's own rule, ~/.omp/agent; honours "
        "PI_CODING_AGENT_DIR and OMP_PROFILE)",
    )
    install.set_defaults(func=cmd_install)

    uninstall = sub.add_parser("uninstall", help="remove Beacon's hook entries")
    uninstall.add_argument("--settings", default=str(DEFAULT_SETTINGS))
    uninstall.add_argument("--target-dir", default=str(DEFAULT_TARGET_DIR))
    uninstall.add_argument("--omp-dir", help="omp's agent directory, if not the default one")
    uninstall.set_defaults(func=cmd_uninstall)

    headers = sub.add_parser(
        "mcp-headers", help="print the auth header for Beacon's MCP server (headersHelper)"
    )
    headers.set_defaults(func=cmd_mcp_headers)

    waiting = sub.add_parser(
        "waiting",
        help="print the ids of the operator's replies waiting for the session named on stdin",
    )
    waiting.set_defaults(func=cmd_waiting)

    # Not for people: `report` starts it, detached, when a session goes idle.
    watch = sub.add_parser("wake-watch", help=argparse.SUPPRESS)
    watch.set_defaults(func=cmd_wake_watch)

    try:
        args = parser.parse_args()
    except SystemExit:
        # Parsing failed (or --help). If this looks like a hook run, exit 0:
        # exit 2 from a hook tells Claude Code to block the tool call.
        if "waiting" in sys.argv[1:]:
            print_waiting([])  # the extension always expects its one line
            sys.exit(0)
        if "report" in sys.argv[1:] or "wake-watch" in sys.argv[1:]:
            sys.exit(0)
        raise

    try:
        args.func(args)
    except InstallError as exc:
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        if args.command in ("report", "waiting", "wake-watch"):
            return  # Beacon down, network error, anything: never fail the hook
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    # Run as a script this module is `__main__`; beacon_install's `import beacon_reporter`
    # must get this same module, not load the file a second time.
    sys.modules.setdefault("beacon_reporter", sys.modules[__name__])
    main()
