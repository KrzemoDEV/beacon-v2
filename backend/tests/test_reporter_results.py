"""The reporter's step results (``BEACON_TOOL_RESULTS=1``) and its machine OS line.

The reporter is a standalone script (it cannot import Beacon), so it is loaded from its file.
The end-to-end tests, against a fake Beacon, are in test_reporter.py.
"""

import importlib.util
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from beacon.ingest.event import IngestEvent
from tests.reporter_helpers import load_installer

REPORTER = Path(__file__).resolve().parents[2] / "reporter" / "beacon_reporter.py"


@pytest.fixture(scope="module")
def reporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("beacon_reporter_results", REPORTER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PYTEST_OUTPUT = (
    "============================= test session starts ==============================\n"
    "collected 12 items\n"
    "\n"
    "tests/test_app.py ............                                           [100%]\n"
    "\n"
    "============================== 12 passed in 1.84s ==============================\n"
)
FAILED_OUTPUT = (
    "FAILED tests/test_app.py::test_one - AssertionError\n"
    "=========================== short test summary info ============================\n"
    "\x1b[31m=================== 3 failed, 212 passed in 9.10s ===================\x1b[0m\n"
    "\n"
)


def _bash(stdout: str, stderr: str = "") -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": "uv run pytest"},
        "tool_response": {"stdout": stdout, "stderr": stderr, "interrupted": False},
    }


# --- what the result says ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        pytest.param(_bash(PYTEST_OUTPUT), "12 passed in 1.84s", id="pytest-success"),
        pytest.param(_bash("ok\n"), "ok", id="one-line"),
        pytest.param(
            _bash("", "fatal: not a git repository\n"),
            "fatal: not a git repository",
            id="stderr-when-stdout-is-empty",
        ),
        pytest.param(_bash("built\n", "warning: deprecated\n"), "built", id="stdout-wins"),
        pytest.param(_bash("a\tb   c\r\n"), "a b c", id="whitespace-collapsed"),
        pytest.param(_bash("step 1\rstep 2\rdone 100%\n"), "done 100%", id="progress-bar"),
    ],
)
def test_a_command_reports_its_last_line(
    reporter: ModuleType, payload: dict[str, Any], expected: str
) -> None:
    assert reporter.build_result("PostToolUse", payload) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # omp sends the failed tool's text as both fields.
        pytest.param(
            {"tool_name": "Bash", "tool_response": FAILED_OUTPUT, "error": FAILED_OUTPUT},
            "3 failed, 212 passed in 9.10s",
            id="omp-failure",
        ),
        # Claude Code sends the error text.
        pytest.param(
            {"tool_name": "Bash", "error": "Exit code 2\nmake: *** [test] Error 2\n"},
            "make: *** [test] Error 2",
            id="claude-code-failure",
        ),
        # A failure of any tool says why, not only a command's.
        pytest.param(
            {"tool_name": "Edit", "error": "File has not been read yet. Read it first."},
            "File has not been read yet. Read it first.",
            id="other-tool-failure",
        ),
    ],
)
def test_a_failure_reports_its_last_line(
    reporter: ModuleType, payload: dict[str, Any], expected: str
) -> None:
    assert reporter.build_result("PostToolUseFailure", payload) == expected


def test_a_huge_output_gives_a_clipped_line_from_its_end(reporter: ModuleType) -> None:
    lines = [f"line {n}" for n in range(200_000)]
    result = reporter.build_result("PostToolUse", _bash("\n".join(lines) + "\n" + "x" * 5000))

    assert result == "x" * (reporter.RESULT_LIMIT - 1) + "…"
    assert len(result) == reporter.RESULT_LIMIT


@pytest.mark.parametrize(
    "output",
    [
        "=" * 60_000 + "x",
        "x" + "=" * 60_000 + "x",
        "-" * 30_000 + " " + "=" * 30_000 + "x",
        "\x1b[" + "0" * 60_000,
        "\x1b]" + "a" * 60_000,
    ],
    ids=["rule-then-text", "text-rule-text", "two-rules", "open-csi", "open-osc"],
)
def test_a_long_unbroken_line_is_cheap(reporter: ModuleType, output: str) -> None:
    # The hook runs on every tool call: no output may make building its line slow.
    started = time.perf_counter()
    result = reporter.build_result("PostToolUse", _bash(output))
    assert time.perf_counter() - started < 0.2
    assert result is None or len(result) <= reporter.RESULT_LIMIT


def test_a_line_cut_before_cleaning_is_marked_as_cut(reporter: ModuleType) -> None:
    # Mostly whitespace, so the cleaned line is short, but the line went on.
    result = reporter.build_result("PostToolUse", _bash("12 passed" + " " * 5000 + "more"))

    assert result == "12 passed…"


@pytest.mark.parametrize(
    "noise",
    [
        "\u061c",  # Arabic letter mark
        "\ufeff",  # byte order mark / zero-width no-break space
        "\u2060\u2061\u2062\u2063\u2064",  # word joiner and invisible operators
        "\u202e\u2066",  # bidi override and isolate
        "\x9b31m",  # 8-bit CSI
        "\x1bPq#0;2;0;0;0\x1b\\",  # DCS (sixel) string
        "\x90q#0;2\x9c",  # 8-bit DCS string
        "\x1b_payload\x1b\\",  # APC string
    ],
    ids=["alm", "bom", "invisible-operators", "bidi", "c1-csi", "dcs", "c1-dcs", "apc"],
)
def test_invisible_characters_and_terminal_strings_are_removed(
    reporter: ModuleType, noise: str
) -> None:
    result = reporter.build_result("PostToolUse", _bash(f"{noise}12 passed{noise}\n"))

    assert result == "12 passed"


@pytest.mark.parametrize(
    ("hook", "payload"),
    [
        pytest.param("PostToolUse", _bash(""), id="empty"),
        pytest.param("PostToolUse", _bash("\n  \n\t\n"), id="blank-lines"),
        pytest.param("PostToolUse", _bash("=====\n-----\n"), id="only-rules"),
        pytest.param("PostToolUse", _bash("\x1b[0m\x1b[2K\n"), id="only-escapes"),
        pytest.param("PostToolUse", _bash("PK\x03\x04\x00\x00binary"), id="binary"),
        # Cut by omp's extension, which keeps the start: its last line is from the middle.
        pytest.param("PostToolUse", _bash("collected 900 items\ntests/a.py ....…"), id="cut"),
        pytest.param(
            "PostToolUse",
            {"tool_name": "Bash", "tool_response": {"isImage": True, "stdout": "iVBORw0KGgo"}},
            id="image",
        ),
        pytest.param(
            "PostToolUse",
            {"tool_name": "Bash", "tool_response": [{"type": "image", "data": "..."}]},
            id="structured",
        ),
        pytest.param("PostToolUse", {"tool_name": "Bash", "tool_response": 42}, id="number"),
        pytest.param("PostToolUse", {"tool_name": "Bash"}, id="no-response"),
        pytest.param("PostToolUseFailure", {"tool_name": "Bash", "error": None}, id="no-error"),
        # A tool that is not a command returns content (a file, search hits): never sent.
        pytest.param(
            "PostToolUse",
            {"tool_name": "Read", "tool_response": "SECRET-FILE-CONTENT\n"},
            id="read",
        ),
        pytest.param(
            "PostToolUse",
            {"tool_name": "Grep", "tool_response": {"stdout": "src/app.py:1: x\n"}},
            id="grep",
        ),
        pytest.param("PreToolUse", _bash("12 passed\n"), id="not-a-result-hook"),
        pytest.param("Stop", _bash("12 passed\n"), id="stop"),
    ],
)
def test_no_result_when_there_is_no_line_to_send(
    reporter: ModuleType, hook: str, payload: dict[str, Any]
) -> None:
    assert reporter.build_result(hook, payload) is None


def test_building_a_result_never_raises(reporter: ModuleType) -> None:
    class Hostile(dict[str, Any]):
        def get(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("boom")

    assert reporter.build_result("PostToolUse", Hostile(tool_name="Bash")) is None


# --- the opt-in --------------------------------------------------------------------------


def test_the_event_carries_the_result_only_when_the_machine_opted_in(
    reporter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"session_id": "s-1", **_bash(PYTEST_OUTPUT)}

    monkeypatch.setattr(reporter, "TOOL_RESULTS_ENABLED", False)
    assert "result" not in reporter.build_event("PostToolUse", payload)

    monkeypatch.setattr(reporter, "TOOL_RESULTS_ENABLED", True)
    event = reporter.build_event("PostToolUse", payload)
    assert event["result"] == "12 passed in 1.84s"
    assert IngestEvent.model_validate(event).result == "12 passed in 1.84s"


def test_no_result_means_no_result_field(
    reporter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reporter, "TOOL_RESULTS_ENABLED", True)
    event = reporter.build_event("PostToolUse", {"session_id": "s-1", **_bash("")})

    assert "result" not in event


# --- the machine's OS ----------------------------------------------------------------------

UBUNTU = """\
PRETTY_NAME="Ubuntu 24.04.1 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION="24.04.1 LTS (Noble Numbat)"
ID=ubuntu
ID_LIKE=debian
"""
FEDORA = """\
# a comment
NAME='Fedora Linux'
VERSION_ID=41
PRETTY_NAME="Fedora Linux 41 (Workstation Edition)"
"""
ARCH = 'NAME="Arch Linux"\nPRETTY_NAME="Arch Linux"\nID=arch\nBUILD_ID=rolling\n'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(UBUNTU, "Ubuntu 24.04", id="ubuntu"),
        pytest.param(FEDORA, "Fedora Linux 41", id="fedora"),
        pytest.param(ARCH, "Arch Linux", id="rolling-without-version"),
        pytest.param('PRETTY_NAME="Some Linux"\n', "Some Linux", id="pretty-name-only"),
        pytest.param('garbage\nNAME="unclosed\n', None, id="unreadable"),
        pytest.param("", None, id="empty"),
    ],
)
def test_os_release_parsing(reporter: ModuleType, text: str, expected: str | None) -> None:
    assert reporter.parse_os_release(text) == expected


def test_a_linux_machine_reads_its_os_release(reporter: ModuleType, tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    found = tmp_path / "os-release"
    found.write_text(UBUNTU)

    assert reporter.os_name("Linux", (missing, found)) == "Ubuntu 24.04"


def test_a_linux_machine_without_os_release_names_its_kernel(
    reporter: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reporter.platform, "release", lambda: "6.8.0-45-generic")

    assert reporter.os_name("Linux", (tmp_path / "missing",)) == "Linux 6.8.0-45-generic"


@pytest.mark.parametrize(("version", "expected"), [("15.1", "macOS 15.1"), ("", "macOS")])
def test_a_mac_names_its_macos_version(
    reporter: ModuleType, monkeypatch: pytest.MonkeyPatch, version: str, expected: str
) -> None:
    monkeypatch.setattr(reporter.platform, "mac_ver", lambda: (version, ("", "", ""), "arm64"))

    assert reporter.os_name("Darwin") == expected


def test_platform_fields_are_clipped_and_never_raise(
    reporter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reporter, "os_name", lambda: "x" * 500)
    monkeypatch.setattr(reporter.platform, "machine", lambda: "arm64")
    fields = reporter.platform_fields()
    assert fields == {"os": "x" * (reporter.OS_LIMIT - 1) + "…", "arch": "arm64"}

    def broken() -> str:
        raise OSError("no uname")

    monkeypatch.setattr(reporter.platform, "machine", broken)
    assert reporter.platform_fields() == {"os": "x" * (reporter.OS_LIMIT - 1) + "…"}
    monkeypatch.setattr(reporter, "os_name", broken)
    assert reporter.platform_fields() == {}


def test_the_os_goes_out_with_session_start_only(
    reporter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reporter, "platform_fields", lambda: {"os": "macOS 15.1", "arch": "arm64"})

    start = reporter.build_event("SessionStart", {"session_id": "s-1"})
    assert (start["os"], start["arch"]) == ("macOS 15.1", "arm64")
    parsed = IngestEvent.model_validate(start)
    assert (parsed.os, parsed.arch) == ("macOS 15.1", "arm64")

    tool = reporter.build_event("PreToolUse", {"session_id": "s-1", **_bash("")})
    assert "os" not in tool and "arch" not in tool


def test_enrollment_sends_the_os(reporter: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    installer = load_installer(reporter)
    monkeypatch.setattr(
        reporter, "platform_fields", lambda: {"os": "Ubuntu 24.04", "arch": "x86_64"}
    )
    sent: list[dict[str, Any]] = []

    def request(method: str, url: str, body: dict[str, Any]) -> tuple[int, bytes]:
        sent.append(body)
        return 200, b'{"token": "bm_x"}'

    monkeypatch.setattr(reporter, "_request", request)

    assert installer.enroll("https://beacon.example", "be_x", "studio") == "bm_x"
    assert (sent[0]["os"], sent[0]["arch"]) == ("Ubuntu 24.04", "x86_64")
