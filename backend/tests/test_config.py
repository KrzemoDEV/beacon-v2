import re
import stat
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import make_url

from beacon.config import Settings


def test_a_status_entry_cannot_outlive_its_partition() -> None:
    # Day partitions are dropped after the retention period; an entry still
    # visible by its TTL would vanish with them.
    with pytest.raises(ValidationError, match="RETENTION"):
        Settings(ledger_status_ttl_days=40, ledger_ephemeral_retention_days=30)


def test_ttl_equal_to_retention_is_fine() -> None:
    settings = Settings(ledger_status_ttl_days=30, ledger_ephemeral_retention_days=30)
    assert settings.ledger_status_ttl_days == 30


@pytest.mark.parametrize(
    ("given", "stored"), [("debug", "DEBUG"), ("INFO", "INFO"), (" warning ", "WARNING")]
)
def test_log_level_is_case_insensitive(given: str, stored: str) -> None:
    assert Settings(log_level=given).log_level == stored


def test_an_unknown_log_level_is_refused_at_start() -> None:
    # logging.basicConfig(level="LOUD") would fail on the first request instead.
    with pytest.raises(ValidationError, match="log_level"):
        Settings(log_level="LOUD")


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("https://beacon.example.com", "https://beacon.example.com"),
        ("https://beacon.example.com/", "https://beacon.example.com"),
        (" http://192.0.2.7:8000 ", "http://192.0.2.7:8000"),
        ("", None),
    ],
)
def test_public_url_is_normalised(given: str, stored: str | None) -> None:
    assert Settings(public_url=given).public_url == stored


@pytest.mark.parametrize(
    "bad", ["beacon.example.com", "ftp://beacon.example.com", "https://", "http://["]
)
def test_a_public_url_that_cannot_work_is_refused_at_start(bad: str) -> None:
    # Unvalidated, it silently disabled the cross-origin allowance behind a proxy.
    with pytest.raises(ValidationError, match="public_url"):
        Settings(public_url=bad)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        # Every live session would count as stale, and the lease sweep would
        # take every task back within a minute.
        ("stale_after_seconds", 0),
        ("stale_after_seconds", 59),
        ("stale_after_seconds", 7 * 24 * 3600 + 1),
        ("worker_poll_seconds", 0),
        ("job_lease_seconds", 0),
        ("job_lease_seconds", -1),
        ("login_max_age_days", 0),
    ],
)
def test_a_setting_out_of_its_bounds_is_refused_at_start(field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        Settings.model_validate({field: value})


def test_the_default_staleness_takes_the_same_bounds_as_a_projects() -> None:
    # The project table's CHECK and this setting share their limits.
    assert Settings.model_validate({"stale_after_seconds": 60}).stale_after == timedelta(minutes=1)
    assert Settings.model_validate({"stale_after_seconds": 7 * 24 * 3600}).stale_after == (
        timedelta(days=7)
    )


def test_the_default_database_url_carries_no_credentials() -> None:
    # The field's default, not Settings(): that would read the environment.
    url = make_url(Settings.model_fields["database_url"].default)
    assert (url.username, url.password) == (None, None)
    # PGUSER and PGPASSWORD (or ~/.pgpass) fill them in; the rest points at a local database.
    assert (url.host, url.port, url.database) == ("localhost", 5432, "beacon")


def test_the_environment_sets_the_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEACON_DATABASE_URL", "postgresql+asyncpg://db.example/other")
    assert Settings().database_url == "postgresql+asyncpg://db.example/other"


def test_the_default_heartbeat_file_is_not_in_a_world_writable_directory() -> None:
    # In /tmp any local user could keep the file fresh, or plant a symlink for the worker to write.
    directory = Settings.model_fields["worker_heartbeat_file"].default.parent
    assert directory.is_dir()
    assert not directory.stat().st_mode & stat.S_IWOTH


def test_compose_passes_every_setting_the_env_example_offers() -> None:
    """compose.yaml hands the containers only the variables it lists: one that is missing
    there can be set in .env and changes nothing, without a word."""
    root = Path(__file__).parents[2]
    example = (root / ".env.example").read_text("utf-8")
    offered = set(re.findall(r"^#? ?(BEACON_[A-Z_]+)=\S*$", example, re.M))
    compose = yaml.safe_load((root / "compose.yaml").read_text("utf-8"))
    # Those compose.yaml reads for itself (the image, the published port) are in its text.
    used = set(re.findall(r"\$\{(BEACON_[A-Z_]+)", (root / "compose.yaml").read_text("utf-8")))

    assert offered - used == set()
    assert compose["services"]["app"]["environment"].items() >= compose["x-beacon-env"].items()
    assert compose["services"]["worker"]["environment"].items() >= compose["x-beacon-env"].items()
