"""docker/upgrade-env.sh: an upgrade keeps an existing installation reachable as it was."""

import subprocess
from pathlib import Path

from tests.conftest import BACKEND_DIR

SCRIPT = BACKEND_DIR.parent / "docker" / "upgrade-env.sh"


def upgrade(env_file: Path) -> str:
    result = subprocess.run(
        ["bash", str(SCRIPT)],
        env={"ENV_FILE": str(env_file), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_an_env_from_before_keeps_its_ports_on_every_interface(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PASSWORD=pw\nPHOENIX_SECRET=s3cret-value\n")

    output = upgrade(env_file)

    assert env_file.read_text() == (
        "POSTGRES_PASSWORD=pw\nPHOENIX_SECRET=s3cret-value\n"
        "BEACON_BIND_ADDRESS=0.0.0.0\nPHOENIX_BIND_ADDRESS=0.0.0.0\n"
    )
    assert "s3cret-value" not in output
    # Running it again changes nothing.
    assert "up to date" in upgrade(env_file)
    assert env_file.read_text().count("BIND_ADDRESS") == 2


def test_a_chosen_address_and_an_env_without_tracing_are_left_alone(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    content = "POSTGRES_PASSWORD=pw\nBEACON_BIND_ADDRESS=127.0.0.1\n"
    env_file.write_text(content)

    assert "up to date" in upgrade(env_file)
    assert env_file.read_text() == content
