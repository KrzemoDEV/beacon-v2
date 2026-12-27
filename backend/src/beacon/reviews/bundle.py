"""What a machine downloads to review a pull request: the repository at the
run's commit, and Beacon's words about the change (docs/agent.md#code-reviews).

A gzip'd tar with ``prompt.md`` and ``schema.json``, ``review/`` (``PR.md``,
``diff.patch``, ``brief.md`` when the run has one) and ``src/``, the repository.
The agent refuses a whole bundle for one link or odd path, so only plain files
under plain paths go in.

**Never in memory.** The repository is GitHub's archive of the commit, streamed
to a file and packed again under ``src/`` into another, by a thread. The second
is kept for the last ``KEPT`` commits: a full review asks for the same one
three times, and an agent that stops waiting (30 s without a byte) finds it
finished when it asks again. A gzip file may consist of several, one after the
other, so each run's own part is packed apart and sent before it.

**The commit is checked with GitHub** when the bundle is asked for: after a push
the diff would be of another commit than the code, so the run fails instead.
"""

import asyncio
import gzip
import io
import os
import tarfile
import tempfile
import weakref
import zlib
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from typing import IO, BinaryIO, Final
from weakref import WeakKeyDictionary

from sqlalchemy.ext.asyncio import AsyncSession

from beacon.auth.principals import Principal
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import Diff, RunBrief, RunStatus
from beacon.errors import BadGateway, Conflict
from beacon.github.client import (
    MAX_PR_FILES,
    GitHubClient,
    GitHubError,
    GitHubUnavailable,
    PrFile,
    PullRequest,
)
from beacon.github.snapshot import CappedReader, is_generated, repo_path
from beacon.models import Project, Pull, PullBrief, ReviewRun
from beacon.reviews import prompt, run_rows
from beacon.reviews.brief import Brief
from beacon.reviews.results import NOT_RUNNING, own_run
from beacon.reviews.service import from_github, pr_ref, read_with_files
from beacon.text import visible_line

# The agent's limits (agent/src/beacon_agent/bundle.py). Not Final: tests lower them.
MAX_BUNDLE_BYTES = 100 * 1024 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
MAX_ENTRIES = 100_000
# Room for the run's own part beside the repository in each of them.
RESERVED_BYTES: Final = 64 * 1024 * 1024
RESERVED_ENTRIES: Final = 100
# "src/" is one level of the agent's fifty.
MAX_DEPTH: Final = 49
KEPT: Final = 2
CHUNK: Final = 256 * 1024

TOO_LARGE: Final = "the repository is too large to be reviewed on a machine"


@dataclass(frozen=True, slots=True)
class Bundle:
    # The run's own part, then the repository.
    own: bytes
    source: "Packed"

    @property
    def size(self) -> int:
        return len(self.own) + self.source.size

    def chunks(self) -> Iterator[bytes]:
        yield self.own
        yield from self.source.chunks()


@dataclass(frozen=True, slots=True)
class _Told:
    """What the run's row and its project say, read before GitHub is asked."""

    pull_id: str
    diff: Diff
    brief: str | None
    guidelines: str | None


async def build(
    db: AsyncSession, settings: Settings, github: GitHubClient, machine: Principal, run_id: str
) -> Bundle:
    """The bundle of a run, for the machine it was sent to. Commits.

    Raises:
        Forbidden, NotFound: as ``results.own_run``.
        Conflict: the run is not running, or it just failed: the pull request
            has other changes, or its code cannot be had.
        BadGateway: GitHub does not answer; asking again may help.
    """
    run = await own_run(db, settings, machine, run_id)
    if run.status != RunStatus.RUNNING.value:
        raise Conflict(NOT_RUNNING)
    # From here the machine works on it (run_rows.on_action_final).
    run.started_at = run.started_at or utcnow()
    told = await _told(db, run)
    await db.commit()
    try:
        ref = await pr_ref(db, settings, told.pull_id)
        found, files = await read_with_files(github, ref)
        gone = run_rows.moved(told.diff, Diff(found.head_sha, found.base_ref))
        if gone is not None:
            raise Conflict(gone)
        source = await from_github(repository(github, ref.repo, told.diff.head_sha))
        bundle = Bundle(own=_own_part(told, found, files), source=source)
        if bundle.size > MAX_BUNDLE_BYTES:
            raise Conflict(TOO_LARGE)
    except (BadGateway, Conflict) as exc:
        # Without a cause: the pull request changed while it was read.
        if isinstance(exc, BadGateway) and (
            exc.__cause__ is None or isinstance(exc.__cause__, GitHubUnavailable)
        ):
            raise
        # Asking again would not help: the run says why, not the machine.
        await _fail(db, run_id, exc.message)
        raise Conflict(exc.message) from exc
    return bundle


async def _told(db: AsyncSession, run: ReviewRun) -> _Told:
    pull = await db.get_one(Pull, run.pull_id)
    project = None if pull.project_id is None else await db.get(Project, pull.project_id)
    brief = None
    if run.brief == RunBrief.WITH.value:
        row = await db.get_one(PullBrief, (run.pull_id, run.commit_sha, run.base_branch))
        brief = Brief.model_validate(row.content).markdown()
    return _Told(
        pull_id=run.pull_id,
        diff=run.diff,
        brief=brief,
        guidelines=None if project is None else project.review_guidelines,
    )


async def _fail(db: AsyncSession, run_id: str, reason: str) -> None:
    run = await run_rows.locked(db, run_id)
    if run is not None and run.status == RunStatus.RUNNING.value:
        await run_rows.fail(db, run, reason)
    await db.commit()


# --- the run's own part ----------------------------------------------------------------------


def _own_part(told: _Told, pull: PullRequest, files: Sequence[PrFile]) -> bytes:
    texts = {
        "prompt.md": prompt.prompt(with_brief=told.brief is not None, guidelines=told.guidelines),
        "schema.json": prompt.SCHEMA,
        "review/PR.md": about(pull),
        "review/diff.patch": diff_patch(files),
    }
    if told.brief is not None:
        texts["review/brief.md"] = told.brief
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w") as tar:
        for name, text in texts.items():
            # A branch or file name may hold half a character.
            _add(tar, name, io.BytesIO(data := text.encode("utf-8", "replace")), len(data))
        # Before the end-of-archive mark: the repository follows.
        entries = packed.getvalue()
    return gzip.compress(entries, compresslevel=6)


def about(pull: PullRequest) -> str:
    """``PR.md``: the pull request in its author's words."""
    author = visible_line(pull.author or "an account that is gone")
    return (
        f"# {visible_line(pull.title)}\n\n"
        f"By {author}: `{visible_line(pull.head_ref)}` into `{visible_line(pull.base_ref)}`.\n\n"
        f"{pull.body.strip() or '(The author wrote no description.)'}\n"
    )


def diff_patch(files: Sequence[PrFile]) -> str:
    """``diff.patch``: every file's diff as git writes it. The files without a
    readable one are named first, so that nothing changes unseen."""
    hidden = [(file, reason) for file in files if (reason := _hidden(file)) is not None]
    lines = []
    if hidden:
        lines.append("# Changed, but not shown below; read them in the repository if they matter:")
        lines += [
            f"# - {visible_line(file.path)} ({file.status}, +{file.additions} "
            f"-{file.deletions}): {reason}"
            for file, reason in hidden
        ]
    if len(files) >= MAX_PR_FILES:
        lines.append(f"# Only the first {MAX_PR_FILES} changed files are here: there may be more.")
    for file in files:
        if file.patch is not None and not is_generated(file.path):
            lines += [*_header(file), file.patch.removesuffix("\n")]
    return "\n".join(lines) + "\n"


def _hidden(file: PrFile) -> str | None:
    """Why the diff of ``file`` is not shown; None when it is."""
    if file.patch is not None:
        return "generated" if is_generated(file.path) else None
    if file.additions + file.deletions > 0:
        return "too large for GitHub to show"
    if file.status == "renamed":
        return f"only renamed, from {visible_line(file.previous_path or 'another name')}"
    return "binary, or without a change to its lines"


def _header(file: PrFile) -> list[str]:
    old = visible_line(file.previous_path or file.path)
    new = visible_line(file.path)
    return [
        f"diff --git a/{old} b/{new}",
        "--- /dev/null" if file.status == "added" else f"--- a/{old}",
        "+++ /dev/null" if file.status == "removed" else f"+++ b/{new}",
    ]


def _add(tar: tarfile.TarFile, name: str, content: IO[bytes], size: int) -> None:
    # A new entry: nothing of the original's owner, mode or times.
    entry = tarfile.TarInfo(name)
    entry.size = size
    tar.addfile(entry, content)


# --- the repository --------------------------------------------------------------------------


class Packed:
    """A packed repository, in a file without a name: it is gone once nobody
    holds this object any more. Readers do not disturb each other."""

    def __init__(self) -> None:
        self.file = tempfile.TemporaryFile()  # noqa: SIM115 (closed with this object)
        weakref.finalize(self, self.file.close)

    @property
    def size(self) -> int:
        return os.fstat(self.file.fileno()).st_size

    def chunks(self) -> Iterator[bytes]:
        offset = 0
        while chunk := os.pread(self.file.fileno(), CHUNK, offset):
            offset += len(chunk)
            yield chunk


# The app's one client keeps its last few, keyed weakly like github/snapshot.py's.
# A task: whoever asks while one is being made waits for the same.
_recent: WeakKeyDictionary[GitHubClient, OrderedDict[tuple[str, str], asyncio.Task[Packed]]] = (
    WeakKeyDictionary()
)


async def repository(client: GitHubClient, repo: str, sha: str) -> Packed:
    """``repo`` at ``sha`` under ``src/``, packed as the end of a bundle.

    Raises:
        GitHubError: GitHub did not give the archive, or it cannot be used.
    """
    recent = _recent.setdefault(client, OrderedDict())
    key = (repo, sha)
    task = recent.get(key)
    if task is None:
        task = recent[key] = asyncio.create_task(_make(client, repo, sha))
        task.add_done_callback(partial(_forget_failed, recent, key))
    recent.move_to_end(key)
    while len(recent) > KEPT:
        recent.popitem(last=False)
    # It goes on when this request is given up: the agent asks again.
    return await asyncio.shield(task)


def _forget_failed(
    recent: OrderedDict[tuple[str, str], asyncio.Task[Packed]],
    key: tuple[str, str],
    task: asyncio.Task[Packed],
) -> None:
    """Whatever it failed with (GitHub, a full disk), the next request starts over."""
    if (task.cancelled() or task.exception() is not None) and recent.get(key) is task:
        del recent[key]


async def _make(client: GitHubClient, repo: str, sha: str) -> Packed:
    packed = Packed()
    with tempfile.TemporaryFile() as archive:
        await client.save_tarball(repo, sha, archive)
        archive.seek(0)
        await asyncio.to_thread(_repack, archive, packed.file)
    return packed


def _repack(archive: BinaryIO, out: BinaryIO) -> None:
    """GitHub's ``archive`` into ``out``: its plain files under ``src/``."""
    unpacked = CappedReader(gzip.GzipFile(fileobj=archive), MAX_UNPACKED_BYTES - RESERVED_BYTES)
    folders: set[str] = set()
    files = 0
    top: str | None = None
    try:
        with (
            gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=6, mtime=0) as packed,
            tarfile.open(fileobj=packed, mode="w") as tar,
            # "r|": read once from front to back.
            tarfile.open(fileobj=unpacked, mode="r|") as given,
        ):
            root = tarfile.TarInfo("src")
            root.type = tarfile.DIRTYPE
            tar.addfile(root)
            for member in given:
                # GitHub puts everything under one directory: the first entry's.
                top = top if top is not None else member.name.partition("/")[0]
                path = repo_path(member.name, top) if member.isreg() else None
                if path is None or path.count("/") >= MAX_DEPTH:
                    continue
                content = given.extractfile(member)
                assert content is not None  # a regular file has content
                _add(tar, f"src/{path}", content, member.size)
                files += 1
                parts = path.split("/")[:-1]
                folders.update("/".join(parts[:depth]) for depth in range(1, len(parts) + 1))
                if files + len(folders) > MAX_ENTRIES - RESERVED_ENTRIES:
                    raise GitHubError(TOO_LARGE)
    except (tarfile.TarError, gzip.BadGzipFile, EOFError, zlib.error):
        raise GitHubError("the repository archive from GitHub is not a readable tar.gz") from None
    # Its readers read the file itself, past Python's buffer.
    out.flush()
