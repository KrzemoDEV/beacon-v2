"""GET /api/kb/mcp-setup: the commands that connect a machine's omp and Claude
Code to the KB's own MCP server. They are run here for real, in a throwaway
HOME with stand-ins for ``op`` and ``claude``, so a quoting mistake shows up
as a broken config, not as a string that merely looks right."""

import json
import os
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import PASSWORD

REF = "op://Home Lab/kb mcp/credential"
TOKEN = "s3cret-token"


@pytest.fixture
def mcp_client(settings: Settings) -> Iterator[TestClient]:
    configured = settings.model_copy(
        update={
            "kb_mcp_url": "http://kb.test:4000/mcp",
            "kb_mcp_name": "team-kb",
            "kb_mcp_token_ref": REF,
        }
    )
    with TestClient(create_app(configured)) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
        yield c


def test_needs_login_and_is_null_when_unset(client: TestClient) -> None:
    assert client.get("/api/kb/mcp-setup").status_code == 401
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204
    response = client.get("/api/kb/mcp-setup")
    assert (response.status_code, response.json()) == (200, None)


def _executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


def _sh(command: str, env: dict[str, str]) -> str:
    done = subprocess.run(
        ["sh", "-c", command], env=env, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_commands_configure_both_clients(mcp_client: TestClient, tmp_path: Path) -> None:
    setup = mcp_client.get("/api/kb/mcp-setup").json()
    assert TOKEN not in json.dumps(setup)
    commands = {c["client"]: c["command"] for c in setup["commands"]}
    assert list(commands) == ["token", "omp", "claude-code"]

    home = tmp_path / "home"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    home.mkdir()
    calls = tmp_path / "claude-calls.jsonl"
    _executable(
        bin_dir / "op",
        f'#!/bin/sh\n[ "$1" = read ] && [ "$2" = "{REF}" ] && echo {TOKEN} && exit 0\nexit 1\n',
    )
    _executable(
        bin_dir / "claude",
        f"#!/bin/sh\n{sys.executable} -c "
        f'\'import json,sys; open(sys.argv[1],"a").write(json.dumps(sys.argv[2:])+"\\n")\' '
        f'{calls} "$@"\n',
    )
    env = {
        "HOME": str(home),
        "PATH": f"{bin_dir}{os.pathsep}{Path(sys.executable).parent}{os.pathsep}/usr/bin:/bin",
    }
    # Somebody's own server in omp's file must survive.
    omp_file = home / ".omp/agent/mcp.json"
    omp_file.parent.mkdir(parents=True)
    omp_file.write_text(json.dumps({"mcpServers": {"beacon": {"type": "http", "url": "x"}}}))

    for client in ("token", "omp", "claude-code"):
        _sh(commands[client], env)

    token_file = home / ".config/team-kb/token"
    assert token_file.read_text().strip() == TOKEN
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600

    servers = json.loads(omp_file.read_text())["mcpServers"]
    assert servers["beacon"] == {"type": "http", "url": "x"}
    entry = servers["team-kb"]
    assert entry["url"] == "http://kb.test:4000/mcp"
    header = entry["headers"]["Authorization"]
    assert header.startswith("!")
    assert _sh(header[1:], env) == f"Bearer {TOKEN}"

    added = [json.loads(line) for line in calls.read_text().splitlines()][-1]
    assert added[:4] == ["mcp", "add-json", "--scope", "user"]
    assert added[4] == "team-kb"
    config = json.loads(added[5])
    assert (config["type"], config["url"]) == ("http", "http://kb.test:4000/mcp")
    assert json.loads(_sh(config["headersHelper"], env)) == {"Authorization": f"Bearer {TOKEN}"}


def test_without_a_token_reference_nothing_is_sent(settings: Settings) -> None:
    from beacon.kb.mcp_setup import kb_mcp_setup

    setup = kb_mcp_setup(settings.model_copy(update={"kb_mcp_url": "http://kb.test/mcp"}))
    assert setup is not None
    assert [c.client for c in setup.commands] == ["omp", "claude-code"]
    assert "Authorization" not in setup.commands[0].command
    assert "headersHelper" not in setup.commands[1].command


@pytest.mark.parametrize(
    "update",
    [
        {"kb_mcp_url": "http://kb.test/mcp' ; rm -rf ~"},
        {"kb_mcp_url": "http://kb.test/$(id)"},
        {"kb_mcp_url": "ftp://kb.test/mcp"},
        {"kb_mcp_name": "two words"},
        {"kb_mcp_name": "x;id"},
        {"kb_mcp_token_ref": "op://vault/item'/field"},
        {"kb_mcp_token_ref": "op://vault/$(id)/field"},
        {"kb_mcp_token_ref": "s3cret-token-pasted-by-mistake"},
    ],
)
def test_values_that_would_break_the_commands_are_refused(
    database_url: str, update: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"database_url": database_url, **update})
