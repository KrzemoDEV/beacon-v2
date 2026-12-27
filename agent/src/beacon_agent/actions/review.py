"""Code reviews: a fresh headless OMP over a snapshot of a pull request.

Beacon sends a run id, a model and a time limit. Everything else is this
machine's: the bundle comes from the configured Beacon (``bundle.py``), and the
command line, the settings (``review_settings.yml``) and the guard extension
(``review_guard.ts``) are the agent's own.

The code under review is untrusted, and OMP would trust the directory it works
in: it loads ``.env``, MCP servers, extensions, settings, context files and even
its system prompt from there. Some of that runs programs, and some pulls in any
file of the machine (``@path``) before a tool is called. So:

* OMP is started from an empty directory and told the snapshot with ``--cwd``:
  no ``.env``.
* Every discovery provider of OMP is off in the settings, whatever directory it
  looks in; the system prompt is the agent's own (``review_system.md``); no MCP
  server is allowed but one that does not exist.
* What is said on stdin is one fixed sentence, since OMP attaches the files a
  prompt mentions with ``@``. Beacon's prompt is a file the reviewer reads.
* The guard is loaded with ``--trusted-extension``, which ends OMP when it does
  not load (``-e`` would go on without it). It holds read, grep and glob inside
  the snapshot.
* OMP gets a small environment (``environment``), not the agent's.

A review belongs to the agent that started it. Unlike a session it is not
adopted: when the agent stops, the review is killed and reported as failed, and
what a crashed agent left is cleaned up at the next start. A marker file per run,
``reviews/<run id>.json``, exists from before the first byte until Beacon has the
result.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from beacon_agent import bundle, procs
from beacon_agent.actions import guards
from beacon_agent.actions.base import ActionFailed
from beacon_agent.bundle import BadBundle, TransferFailed
from beacon_agent.config import Config
from beacon_agent.private import private_dir, private_file, write_private
from beacon_agent.protocol import Action, ReviewPull, clean_text

log = logging.getLogger(__name__)

PACKAGE = Path(__file__).resolve().parents[1]
GUARD = PACKAGE / "review_guard.ts"
SETTINGS = PACKAGE / "review_settings.yml"
SYSTEM = PACKAGE / "review_system.md"
# All that is said to OMP itself. Never anything of Beacon's or of the repository's.
DIFF = f"{bundle.REVIEW_IN_SNAPSHOT}/{bundle.DIFF}"
REQUEST = "Read .review/prompt.md in the current directory, all of it, and do what it asks for."

# The environment of a review's OMP: what a program needs to run and reach the network, where OMP
# keeps the user's login, and the variables of the one provider that is asked.
ALWAYS = frozenset(
    [
        *("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TMP", "TEMP"),
        *("LANG", "LANGUAGE", "TZ"),
        *("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"),
        *("SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS"),
        *("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"),
        *("PI_CONFIG_DIR", "PI_CODING_AGENT_DIR", "OMP_PROFILE", "PI_PROFILE"),
        *("OMP_AUTH_BROKER_URL", "OMP_AUTH_BROKER_TOKEN"),
    ]
)
# A provider's variables start with the first word of its name (OPENROUTER_API_KEY,
# ANTHROPIC_OAUTH_TOKEN); these providers name theirs otherwise.
PROVIDER_PREFIXES = {
    "alibaba": ("ALIBABA_", "BAILIAN_"),
    "amazon": ("AWS_",),
    "anthropic": ("ANTHROPIC_", "FOUNDRY_", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_CLIENT_"),
    "commandcode": ("COMMAND_CODE_", "COMMANDCODE_"),
    "coralbricks": ("CORAL_", "CORALBRICKS_"),
    "coreweave": ("COREWEAVE_", "WANDB_"),
    "charm": ("CHARM_", "HYPER_"),
    "github": ("COPILOT_",),  # not GITHUB_TOKEN: omp does not log in with it
    "google": ("GEMINI_", "GOOGLE_", "GCP_", "GCLOUD_", "CLOUDSDK_"),
    "huggingface": ("HUGGINGFACE_", "HF_TOKEN"),
    "meta": ("META_API_KEY", "MODEL_API_KEY"),
    "nanogpt": ("NANO_GPT_",),
    "sakana": ("SAKANA_", "FUGU_"),
    "scaleway": ("SCW_",),
    "vercel": ("VERCEL_", "AI_GATEWAY_"),
}

# The waits between tries at Beacon: long enough for it to restart.
RETRY_DELAYS = (2.0, 5.0, 15.0, 45.0)
UPLOAD_TIMEOUT_S = 30.0
# The one try while the agent is stopping: the service manager does not wait long.
LAST_UPLOAD_TIMEOUT_S = 5.0
MINUTE_S = 60.0
# OMP gets the time limit too; the agent ends it when it has not stopped by itself.
OVERTIME_S = 15.0

SEVERITIES = frozenset({"high", "medium", "low"})
MAX_FINDINGS = 200
MAX_TITLE = 500
MAX_FILE = 1000
MAX_FAILURE = 4000
USAGE_LIMIT = re.compile(
    r"(usage|plan|rate|spend\w*).?limit|quota|insufficient.{0,20}(credit|balance|funds)|\b429\b",
    re.IGNORECASE,
)

STOPPED = "beacon-agent was stopped while the review was running"
LOST = "the review was lost when beacon-agent stopped"


class ReviewFailed(Exception):
    """Why there are no findings, in words fit for Beacon: no path, no secret."""


@dataclass
class Outcome:
    """What is sent to Beacon; exactly one of ``findings`` and ``error`` is None."""

    findings: list[dict[str, Any]] | None = None
    error: str | None = None
    cost_usd: float | None = None
    tokens: dict[str, int] | None = None
    tool_calls: int = 0
    blocked_calls: int = 0

    def payload(self, seconds: float) -> dict[str, Any]:
        return {
            "findings": self.findings if self.error is None else None,
            "error": self.error,
            "seconds": round(seconds),
            "cost_usd": self.cost_usd,
            "tokens": self.tokens,
            "tool_calls": self.tool_calls,
            "blocked_calls": self.blocked_calls,
        }


# Sent in place of a result that could not be: nothing in it depends on the review.
UNSENDABLE = Outcome(error="the review's result could not be sent").payload(0)
# Beacon's answers that say it does not take this result, not that it wants none.
REFUSED_CONTENT = frozenset({400, 413, 422})


def environment(model: str, extra: tuple[str, ...]) -> dict[str, str]:
    """The part of the agent's environment that the OMP of a review with ``model`` gets."""
    provider = re.split(r"[^a-z0-9]", model.lower())[0]
    prefixes = PROVIDER_PREFIXES.get(provider, (f"{provider.upper()}_",))
    return {
        name: value
        for name, value in os.environ.items()
        if name.upper() in ALWAYS or name.startswith(("LC_", *prefixes)) or name in extra
    }


def arguments(place: Path, params: ReviewPull) -> list[str]:
    """OMP's command line, without the program."""
    return [
        "-p",
        "--mode=json",
        f"--cwd={place / bundle.SNAPSHOT}",
        f"--model={params.model}",
        "--thinking=high",
        f"--max-time={params.max_minutes}m",
        f"--output-schema={place / bundle.SCHEMA}",
        "--tools=read,grep,glob",
        "--auto-approve",
        f"--trusted-extension={GUARD}",
        # A file of the package: OMP looks for a one-line text as a file of the snapshot first.
        f"--system-prompt={SYSTEM}",
        # In place of an APPEND_SYSTEM.md. Its line break makes it a text, not a file name.
        "--append-system-prompt=Finish with the yield tool.\n",
        f"--config={SETTINGS}",
        # A name no repository can know, so that none of its servers is started.
        f"--only-mcp=beacon-review-{params.run_id}",
        "--offline",
        "--no-extensions",
        "--no-skills",
        "--no-rules",
        "--no-context-files",
        "--no-lsp",
        "--no-session",
        "--no-title",
    ]


# --- what OMP said ------------------------------------------------------------------------


@dataclass
class Transcript:
    """OMP's event stream (``--mode json``), read once it has ended."""

    answer: Any = None
    # Did a `read` of Beacon's diff succeed?
    read_diff: bool = False
    provider_error: str = ""
    cost_usd: float | None = None
    tokens: dict[str, int] | None = None


def _amount(value: Any) -> float:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if number and math.isfinite(value) else 0.0


def _answer(args: Any) -> Any:
    """The data of a ``yield`` call: at ``result.data``, ``data`` or ``result``, or the
    arguments themselves, depending on OMP's version."""
    for key in ("result", "data"):
        if isinstance(args, dict) and key in args:
            args = args[key]
    return args


def read_transcript(path: Path) -> Transcript:
    found = Transcript()
    names = {"input": "input", "output": "output", "cache_read": "cacheRead"}
    names["cache_write"] = "cacheWrite"
    diff_reads: set[Any] = set()
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # cut off when OMP was killed
            if not isinstance(event, dict):
                continue
            if event.get("type") == "tool_execution_start":
                args = event.get("args")
                if event.get("toolName") == "yield":
                    found.answer = _answer(args)
                elif event.get("toolName") == "read" and DIFF in json.dumps(args):
                    diff_reads.add(event.get("toolCallId"))
            elif event.get("type") == "tool_execution_end":
                done = event.get("isError") is False
                found.read_diff |= done and event.get("toolCallId") in diff_reads
            message = event.get("message")
            if event.get("type") != "message_end" or not isinstance(message, dict):
                continue
            if message.get("role") != "assistant":
                continue
            if message.get("stopReason") == "error":
                found.provider_error = str(message.get("errorMessage") or "")
            usage = message.get("usage")
            if not isinstance(usage, dict):
                continue
            tokens = found.tokens or dict.fromkeys(names, 0)
            found.tokens = {
                name: tokens[name] + int(_amount(usage.get(key))) for name, key in names.items()
            }
            cost = usage.get("cost")
            total = _amount(cost.get("total")) if isinstance(cost, dict) else 0.0
            found.cost_usd = (found.cost_usd or 0.0) + total
    if found.cost_usd is not None and not math.isfinite(found.cost_usd):
        found.cost_usd = None
    return found


def parse_findings(answer: Any, snapshot: Path) -> list[dict[str, Any]]:
    """The findings of a review's answer; ReviewFailed when it is not one."""
    items = answer.get("findings") if isinstance(answer, dict) else None
    malformed = ReviewFailed("the reviewer's answer does not have the expected form")
    if not isinstance(items, list) or len(items) > MAX_FINDINGS:
        raise malformed

    def text(value: Any, limit: int) -> str:
        if not isinstance(value, str) or not value.strip():
            raise malformed
        # Where the snapshot lies on this machine is nobody's business: paths are the
        # repository's.
        for root in {str(snapshot), str(snapshot.resolve())}:
            value = value.replace(f"{root}/", "").replace(root, ".")
        # Half a surrogate pair is no text: it can be neither sent nor stored.
        value = value.encode("utf-8", "replace").decode("utf-8")
        return clean_text(value).strip()[:limit]

    findings = []
    for item in items:
        if not isinstance(item, dict) or item.get("severity") not in SEVERITIES:
            raise malformed
        line = item.get("line")
        if type(line) is not int or line < 0:
            raise malformed
        findings.append(
            {
                "title": text(item.get("title"), MAX_TITLE),
                "severity": item["severity"],
                "file": text(item.get("file"), MAX_FILE),
                "line": line,
                "failure": text(item.get("failure"), MAX_FAILURE),
            }
        )
    return findings


def _judge(
    code: int, transcript: Transcript, guarded: bool, snapshot: Path
) -> list[dict[str, Any]]:
    """The findings of an OMP that ended by itself, or ReviewFailed saying why not."""
    if code != 0 and USAGE_LIMIT.search(transcript.provider_error):
        raise ReviewFailed("the model's usage limit is reached on this machine")
    if not guarded:
        raise ReviewFailed(
            f"omp did not start the review (exit code {code}); see beacon-agent's log"
        )
    if code == 4 or (code == 0 and transcript.answer is None):
        raise ReviewFailed("the reviewer gave no valid answer")
    if code != 0:
        raise ReviewFailed(f"omp ended with an error (exit code {code}); see beacon-agent's log")
    findings = parse_findings(transcript.answer, snapshot)
    if not transcript.read_diff:
        # Refused, or never tried: "no findings" would then pass for a clean review.
        raise ReviewFailed("the reviewer did not read the change (.review/diff.patch)")
    return findings


# --- running it ------------------------------------------------------------------------------


async def _end(proc: asyncio.subprocess.Process) -> None:
    """End OMP and everything in its process group."""
    if proc.returncode is None:
        procs.terminate(proc.pid)
        await procs.wait_gone(proc.pid, procs.KILL_AFTER_TERM_S, proc)
    procs.kill(proc.pid)  # the whole group: also what outlived OMP itself
    await proc.wait()


class Reviews:
    def __init__(self, config: Config) -> None:
        self.config = config
        # The omp that can run reviews, once found, or why there is none.
        self.omp: str | None = None
        self.problem = ActionFailed("unsupported", "omp has not been looked for yet")
        self.running: dict[str, asyncio.Task[None]] = {}
        self._recoveries: set[asyncio.Task[None]] = set()
        # Tells the threads that download and unpack to give up.
        self._stopping = threading.Event()

    # --- can this machine do it ----------------------------------------------------------

    async def detect(self) -> bool:
        """Is there an OMP with every option a review needs? Asked only where the owner
        switched reviews on."""
        if not self.config.reviews:
            return False
        try:
            self.omp = await self._usable_omp()
        except ActionFailed as exc:
            self.problem = exc
            log.warning("no code reviews: %s", exc.message)
            return False
        return True

    async def _usable_omp(self) -> str:
        if procs.IS_WINDOWS:
            # Ending omp there would leave what it started running.
            raise ActionFailed("unsupported", "code reviews are not offered on Windows")
        omp = guards.omp_executable(self.config.omp_path)
        helptext = await procs.run_capture([omp, "--help"])
        # --help leaves this one out; the complaint about its value shows that omp knows it.
        trusted = await procs.run_capture([omp, "-p", "--trusted-extension=relative", "--version"])
        if helptext is None or trusted is None:
            raise ActionFailed("omp_missing", f"{omp} does not answer --help")
        run = ReviewPull(run_id=str(uuid.UUID(int=0)), model="provider/model")
        wanted = {arg.split("=")[0] for arg in arguments(Path("/"), run) if arg.startswith("--")}
        missing = {flag for flag in wanted if flag not in helptext[1]} - {"--trusted-extension"}
        if "absolute path" not in trusted[1]:
            missing.add("--trusted-extension")
        if missing:
            raise ActionFailed(
                "unsupported", f"{omp} has no {', '.join(sorted(missing))}; update omp"
            )
        return omp

    # --- the action -------------------------------------------------------------------------

    async def start(self, action: Action) -> dict[str, Any]:
        """Take the review on. It runs on its own; from here its outcome, whatever it is,
        goes to Beacon as the run's result."""
        params = action.params
        assert isinstance(params, ReviewPull)
        if not self.config.reviews:
            raise ActionFailed(
                "not_allowed", "code reviews are off on this machine (reviews in its config.toml)"
            )
        if self.omp is None:
            raise self.problem
        if params.run_id in self.running:
            raise ActionFailed("busy", f"review {params.run_id} is running already")
        if len(self.running) >= self.config.max_reviews:
            raise ActionFailed(
                "limit_reached",
                f"{len(self.running)} reviews are running; "
                f"this machine allows {self.config.max_reviews}",
            )
        self._mark(params.run_id, None)
        task = asyncio.create_task(self._review(self.omp, params))
        self.running[params.run_id] = task
        task.add_done_callback(lambda _: self.running.pop(params.run_id, None))
        return {"run_id": params.run_id, "started": True}

    def _place(self, run_id: str) -> Path:
        return self.config.reviews_dir / run_id

    def _marker(self, run_id: str) -> Path:
        return self.config.reviews_dir / f"{run_id}.json"

    def _mark(self, run_id: str, pid: int | None) -> None:
        write_private(self._marker(run_id), json.dumps({"pid": pid}))

    async def _review(self, omp: str, params: ReviewPull) -> None:
        run_id, place, began = params.run_id, self._place(params.run_id), time.monotonic()
        outcome = Outcome()
        stopped = False
        try:
            private_dir(place)
            await self._run(omp, params, place, outcome)
        except asyncio.CancelledError:
            outcome.error, stopped = STOPPED, True
        except (ReviewFailed, BadBundle, TransferFailed) as exc:
            outcome.error = str(exc)
        except Exception:
            log.exception("review %s failed", run_id)
            outcome.error = "the review failed on the machine; see beacon-agent's log"
        try:
            await self._discard(place)
        except asyncio.CancelledError:
            stopped = True  # the thread deletes on; what the review found is still sent
        log.info(
            "review %s: %s", run_id, outcome.error or f"{len(outcome.findings or [])} findings"
        )
        await self._report(run_id, outcome.payload(time.monotonic() - began), last=stopped)

    async def _discard(self, place: Path) -> None:
        """Delete a review's directory. What cannot be deleted must not keep the result back;
        the next start tries again."""
        try:
            await asyncio.to_thread(shutil.rmtree, place)
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("cannot delete %s", place)

    async def _run(self, omp: str, params: ReviewPull, place: Path, outcome: Outcome) -> None:
        archive = place / "bundle.tar.gz"
        await self._retrying(
            lambda: bundle.download(self.config, params.run_id, archive, self._stopping)
        )
        await asyncio.to_thread(bundle.unpack, archive, place, self._stopping)
        archive.unlink()

        snapshot, start_dir = place / bundle.SNAPSHOT, place / "start"
        events, errors, calls = place / "events.jsonl", place / "errors.txt", place / "calls.log"
        start_dir.mkdir()
        request = place / "request.txt"
        request.write_text(REQUEST, encoding="utf-8")
        with (
            request.open("rb") as stdin,
            os.fdopen(private_file(events), "ab") as out,
            os.fdopen(private_file(errors), "ab") as err,
        ):
            try:
                proc = await procs.spawn(
                    [omp, *arguments(place, params)],
                    cwd=start_dir,
                    stdin=stdin,
                    stdout=out,
                    stderr=err,
                    env={
                        **environment(params.model, self.config.review_env),
                        "BEACON_REVIEW_ROOT": str(snapshot),
                        "BEACON_REVIEW_LOG": str(calls),
                    },
                )
            except procs.SpawnError as exc:
                log.warning("cannot start omp: %s", exc)
                raise ReviewFailed("omp cannot be started on this machine") from None
        code: int | None = None
        limit = params.max_minutes * MINUTE_S
        began = time.monotonic()
        try:
            self._mark(params.run_id, proc.pid)
            with contextlib.suppress(TimeoutError):
                code = await asyncio.wait_for(proc.wait(), limit + OVERTIME_S)
        finally:
            await _end(proc)

        transcript = await asyncio.to_thread(read_transcript, events)
        outcome.cost_usd, outcome.tokens = transcript.cost_usd, transcript.tokens
        said = calls.read_text(encoding="utf-8").split() if calls.exists() else []
        outcome.blocked_calls = said.count("blocked")
        outcome.tool_calls = said.count("allowed") + outcome.blocked_calls
        if code != 0:
            # For the owner of the machine, in the agent's log only.
            tail = errors.read_text(encoding="utf-8", errors="replace")[-2000:]
            log.warning(
                "omp ended with %s: %s %s", code, transcript.provider_error[:500], clean_text(tail)
            )
        if code is None or (code != 0 and time.monotonic() - began >= limit):
            raise ReviewFailed(f"the review did not finish within {params.max_minutes} minutes")
        outcome.findings = _judge(code, transcript, "loaded" in said, snapshot)

    # --- telling Beacon ------------------------------------------------------------------------

    async def _retrying(self, attempt: Callable[[], None]) -> None:
        """Run ``attempt`` in a thread, again after a while if it may then work."""
        for delay in RETRY_DELAYS:
            try:
                return await asyncio.to_thread(attempt)
            except TransferFailed as exc:
                if not exc.transient:
                    raise
                log.info("%s; trying again in %.0f s", exc, delay)
            await asyncio.sleep(delay)
        return await asyncio.to_thread(attempt)

    async def _report(self, run_id: str, result: dict[str, Any], *, last: bool = False) -> None:
        """Send the run's result, or else that it cannot be sent: Beacon hears of every run.
        The marker goes once Beacon has an answer or will never take one; otherwise the next
        start reports the run as lost."""
        sending, sent = threading.Lock(), threading.Event()

        def attempt(seconds: float = UPLOAD_TIMEOUT_S) -> None:
            with sending:  # one at a time, and none after one that arrived
                if not sent.is_set():
                    bundle.upload(self.config, run_id, result, seconds)
                    sent.set()

        try:
            try:
                if last:
                    await asyncio.to_thread(attempt, LAST_UPLOAD_TIMEOUT_S)
                else:
                    await self._retrying(attempt)
            except asyncio.CancelledError:  # the agent is stopping: once more, without waits
                last = True
                await asyncio.to_thread(attempt, LAST_UPLOAD_TIMEOUT_S)
            unsendable = False
        except TransferFailed as exc:
            log.warning("review %s was not reported: %s", run_id, exc)
            if exc.transient:
                return
            unsendable = exc.status in REFUSED_CONTENT
        except Exception:
            log.exception("the result of review %s cannot be sent", run_id)
            unsendable = True
        if unsendable and result != UNSENDABLE:
            return await self._report(run_id, UNSENDABLE, last=last)
        self._marker(run_id).unlink(missing_ok=True)

    # --- lifecycle ----------------------------------------------------------------------------

    def recover(self) -> None:
        """At start: end and report what an earlier agent left behind."""
        with contextlib.suppress(FileNotFoundError):
            for left in list(self.config.reviews_dir.iterdir()):
                if left.suffix != ".json":
                    if not self._marker(left.name).exists():
                        shutil.rmtree(left, ignore_errors=True)
                    continue
                self._recovering(self._recover(left.stem))

    def _recovering(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._recoveries.add(task)
        task.add_done_callback(self._recoveries.discard)

    async def _recover(self, run_id: str) -> None:
        try:
            pid = json.loads(self._marker(run_id).read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            pid = None
        # The run id is in omp's command line: a process that only reuses the pid is spared.
        if type(pid) is int and await procs.is_run_of(pid, run_id):
            procs.terminate(pid)
            await procs.wait_gone(pid, procs.KILL_AFTER_TERM_S, None)
            procs.kill(pid)
        await self._discard(self._place(run_id))
        await self._report(run_id, Outcome(error=LOST).payload(0))

    async def close(self) -> None:
        self._stopping.set()
        tasks = [*self.running.values(), *self._recoveries]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
