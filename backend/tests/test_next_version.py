"""scripts/next-version.sh: the version a push to main is released as."""

import subprocess
from pathlib import Path

import pytest

from tests.conftest import BACKEND_DIR

SCRIPT = BACKEND_DIR.parent / "scripts" / "next-version.sh"
GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.run("git", "init", "-q")
        (path / "backend").mkdir()
        self.declare("2.0.0")

    def run(self, *command: str) -> str:
        return subprocess.run(
            command, cwd=self.path, env=GIT_ENV, capture_output=True, text=True, check=True
        ).stdout.strip()

    def declare(self, version: str) -> None:
        manifest = f'[project]\nname = "beacon"\nversion = "{version}"\n'
        (self.path / "backend" / "pyproject.toml").write_text(manifest)

    def commit(self, subject: str) -> None:
        self.run("git", "commit", "-q", "--allow-empty", "-m", subject)

    def next(self) -> str:
        return self.run("bash", str(SCRIPT))


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """A repository whose last release, v2.9.3, was a feature."""
    repo = Repo(tmp_path)
    repo.commit("feat: released already")
    repo.run("git", "tag", "v2.9.3")
    return repo


@pytest.mark.parametrize(
    ("subject", "version"),
    [
        ("fix: a bug", "2.9.4"),
        ("Say on the card that the feat: prefix matters", "2.9.4"),
        ("feature flags are documented", "2.9.4"),
        ("feat: a page", "2.10.0"),
        ("feat(panel): a page (#12)", "2.10.0"),
        ("Merge pull request #12 from KrzemoDEV/feat/page", "2.10.0"),
        ("Merge pull request #12 from KrzemoDEV/fix/feat/page", "2.9.4"),
    ],
)
def test_a_feature_since_the_last_release_is_a_minor(
    repo: Repo, subject: str, version: str
) -> None:
    repo.commit(subject)
    repo.commit("chore: something after it")

    assert repo.next() == version


def test_the_last_release_is_the_highest_version_not_the_last_name(repo: Repo) -> None:
    repo.commit("feat: ten")
    repo.run("git", "tag", "v2.10.0")
    repo.run("git", "tag", "v2.11.0-rc.1")
    repo.commit("fix: after ten")

    assert repo.next() == "2.10.1"


def test_a_higher_version_in_the_manifest_is_released_once(repo: Repo) -> None:
    repo.declare("3.0.0")
    repo.commit("feat: a new major")
    assert repo.next() == "3.0.0"

    repo.run("git", "tag", "v3.0.0")
    assert repo.next() == "3.0.0"  # the release run again

    repo.commit("fix: after the major")
    assert repo.next() == "3.0.1"


def test_a_repository_without_a_release_takes_the_manifests_version(tmp_path: Path) -> None:
    repo = Repo(tmp_path)
    repo.commit("feat: first")

    assert repo.next() == "2.0.0"
