"""A stand-in for the ``omp`` CLI as a code review runs it, for tests only.

    omp --help | --version
    omp -p --mode=json --cwd=<snapshot> ...       a request on stdin

The first word of the snapshot's .review/prompt.md steers it: ``SILENT`` ends without an
answer, ``MALFORMED`` answers in another form, ``SURROGATE`` with half a character,
``LIMIT`` meets the provider's usage limit, ``CRASH`` ends with an error, ``UNGUARDED``
does not load the guard, ``UNREAD`` never
gets to see the diff, ``HANG`` runs until it is killed, beside a child that ignores
SIGTERM; anything else gives one finding.
Every run is appended to $FAKE_OMP_LOG as one JSON line. FAKE_OMP_OLD=1 makes
--help look like an omp without --only-mcp.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FLAGS = """--mode= --cwd= --model= --thinking= --max-time= --output-schema= --tools= --auto-approve
--config= --offline --no-extensions --no-skills --no-rules --no-context-files --no-lsp --no-session
--no-title --system-prompt= --append-system-prompt="""


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def message(**extra: object) -> None:
    usage = {"input": 100, "output": 20, "cacheRead": 5, "cacheWrite": 3, "cost": {"total": 0.25}}
    emit({"type": "message_end", "message": {"role": "assistant", "usage": usage, **extra}})


def answer(data: object) -> None:
    emit({"type": "tool_execution_start", "toolName": "yield", "args": {"result": {"data": data}}})


def main() -> int:
    argv = sys.argv[1:]
    if "--help" in argv:
        print(FLAGS if os.environ.get("FAKE_OMP_OLD") == "1" else FLAGS + " --only-mcp=")
        return 0
    if "--trusted-extension=relative" in argv:
        print("Error: --trusted-extension requires an absolute path: relative")
        return 1
    options = dict(arg.split("=", 1) for arg in argv if "=" in arg)
    snapshot = options["--cwd"]
    prompt = Path(snapshot, ".review", "prompt.md").read_text(encoding="utf-8")
    entry = {
        "pid": os.getpid(),
        "argv": argv,
        "prompt": prompt,
        "stdin": sys.stdin.read(),
        "environment": dict(os.environ),
        "started_in": sorted(os.listdir(".")),
        "snapshot": sorted(
            os.path.relpath(os.path.join(folder, name), snapshot)
            for folder, _, names in os.walk(snapshot)
            for name in names
        ),
        "schema": json.loads(Path(options["--output-schema"]).read_text(encoding="utf-8")),
    }
    mode = prompt.split()[0]
    if mode == "HANG":
        ignore = (
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)"
        )
        entry["child"] = subprocess.Popen([sys.executable, "-c", ignore]).pid
    with open(os.environ["FAKE_OMP_LOG"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    if mode == "UNGUARDED":
        print("Trusted extension failed to load", file=sys.stderr)
        return 1
    with open(os.environ["BEACON_REVIEW_LOG"], "a", encoding="utf-8") as handle:
        handle.write("loaded\nallowed\nblocked\nallowed\n")
    message(stopReason="toolUse")
    read = {"toolCallId": "c1", "toolName": "read"}
    emit({"type": "tool_execution_start", **read, "args": {"path": ".review/diff.patch:1-300"}})
    emit({"type": "tool_execution_end", **read, "isError": mode == "UNREAD"})
    if mode == "HANG":
        time.sleep(300)
    if mode == "SILENT":
        return 0
    if mode == "LIMIT":
        message(stopReason="error", errorMessage="429 usage limit reached for acct_SECRET")
        return 1
    if mode == "CRASH":
        message(stopReason="error", errorMessage=f"no key sk-SECRET in {snapshot}")
        print(f"failed in {snapshot}: sk-SECRET", file=sys.stderr)
        return 1
    if mode == "MALFORMED":
        answer({"findings": [{"title": "no severity"}]})
        return 0
    if mode == "SURROGATE":
        broken = {"title": "Half \ud83d", "severity": "low", "file": "a.py", "line": 1}
        answer({"findings": [{**broken, "failure": "\udc00"}]})
        return 0
    answer({"findings": []})  # a first answer omp refused; the last one counts
    finding = {"title": "Wrong total", "severity": "high", "file": f"{snapshot}/cart.py"}
    answer({"findings": [{**finding, "line": 4, "failure": f"see {snapshot}/cart.py"}]})
    message(stopReason="toolUse")
    return 0


if __name__ == "__main__":
    sys.exit(main())
