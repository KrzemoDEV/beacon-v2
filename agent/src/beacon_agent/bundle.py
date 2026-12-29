"""What a review exchanges with Beacon over HTTP: the bundle (the prompt, the
answer's schema and the pull request's snapshot) comes in, the result goes out.

The address is always the configured ``beacon_url``: nothing Beacon sends names
one, and a redirect is refused, so the agent credential goes nowhere else. The
archive is unpacked by hand, file by file: only plain files and directories, only
below the review's own directory, and never more than the limits here.

These functions block; the caller runs them in a thread. Their exceptions carry
texts that are fit to be sent to Beacon: no path of this machine, no secret.
"""

from __future__ import annotations

import contextlib
import errno
import gzip
import http.client
import json
import os
import shutil
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from beacon_agent import __version__
from beacon_agent.config import Config, ConfigError
from beacon_agent.connection import tls_context
from beacon_agent.private import private_file
from beacon_agent.protocol import clean_text

MAX_BUNDLE_BYTES = 100 * 1024 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
# Files and directories together, those a path only implies included.
MAX_ENTRIES = 100_000
MAX_DEPTH = 50
MAX_PROMPT_BYTES = 1024 * 1024
CHUNK = 256 * 1024
# One wait on the socket, and the whole download.
SOCKET_TIMEOUT_S = 30.0
DOWNLOAD_TIMEOUT_S = 600.0
UNPACK_TIMEOUT_S = 300.0

# What a bundle holds: two files, the repository, and Beacon's own files about the pull request
# (PR.md, diff.patch, ...), which are kept apart so that the repository cannot pass for them.
PROMPT = "prompt.md"
SCHEMA = "schema.json"
SNAPSHOT = "src"
REVIEW = "review"
DIFF = "diff.patch"
# Where the reviewer finds Beacon's files, the prompt among them: in the snapshot, in place of
# whatever the repository has under that name.
REVIEW_IN_SNAPSHOT = ".review"
# Left out of the snapshot, as a second line behind the settings in actions/review.py: OMP takes
# settings and extensions from the repository's `.omp`, and `.git` could make a git command run a
# program. What the pull request changes there is still in its diff.
LEFT_OUT = (".omp", ".git")


class TransferFailed(Exception):
    """A request to Beacon failed; ``transient`` when trying again may help.
    ``status``: what Beacon answered, if it did."""

    def __init__(self, message: str, *, transient: bool, status: int | None = None) -> None:
        super().__init__(message)
        self.transient = transient
        self.status = status


class BadBundle(Exception):
    """The bundle is not one this agent unpacks."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # the 3xx answer then counts as an error


def _open(
    config: Config, run_id: str, what: str, body: bytes | None = None, seconds: float | None = None
) -> Any:
    """The response of ``/api/agent/reviews/<run_id>/<what>``; raises TransferFailed."""
    handlers: list[urllib.request.BaseHandler] = [_NoRedirects()]
    context = tls_context(config)
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    try:
        token = config.read_token()
    except ConfigError:
        raise TransferFailed("the agent credential cannot be read", transient=False) from None
    request = urllib.request.Request(
        f"{config.beacon_url}/api/agent/reviews/{run_id}/{what}",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": f"beacon-agent/{__version__}",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    try:
        return urllib.request.build_opener(*handlers).open(
            request, timeout=seconds or SOCKET_TIMEOUT_S
        )
    except urllib.error.HTTPError as exc:
        exc.close()
        raise TransferFailed(
            f"Beacon answered HTTP {exc.code} to the review's {what}",
            transient=exc.code >= 500 or exc.code in (408, 429),
            status=exc.code,
        ) from None
    # URLError (no connection, TLS), a timeout; an answer that is not HTTP.
    except (OSError, http.client.HTTPException):
        raise TransferFailed(f"Beacon cannot be reached for the {what}", transient=True) from None


def download(config: Config, run_id: str, target: Path, stopped: threading.Event) -> None:
    """The run's bundle, written to ``target``. ``stopped`` ends it early."""
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT_S
    target.unlink(missing_ok=True)  # what an earlier try left
    size = 0
    broken = TransferFailed("the bundle's download broke off", transient=True)
    with (
        _open(config, run_id, "bundle") as response,
        os.fdopen(private_file(target, new=True), "wb") as out,
    ):
        # A connection that closes early looks like the end of the answer.
        announced = response.headers.get("Content-Length")
        while True:
            try:
                chunk = response.read(CHUNK)
            except (OSError, http.client.HTTPException):
                raise broken from None
            if not chunk:
                if announced is not None and announced != str(size):
                    raise broken
                return
            size += len(chunk)
            if size > MAX_BUNDLE_BYTES:
                raise BadBundle(f"the bundle is over {MAX_BUNDLE_BYTES // 2**20} MiB")
            if stopped.is_set() or time.monotonic() > deadline:
                raise TransferFailed("the bundle's download took too long", transient=False)
            out.write(chunk)


def upload(config: Config, run_id: str, result: dict[str, Any], seconds: float) -> None:
    """The run's result; anything but a 2xx answer raises TransferFailed."""
    body = json.dumps(result, allow_nan=False).encode()
    _open(config, run_id, "result", body, seconds).close()


class _Capped:
    """Reads ``source``, at most ``limit`` bytes of it and not for ever: a small archive can
    decompress to any size, in its headers as much as in its files."""

    def __init__(self, source: gzip.GzipFile, limit: int, stopped: threading.Event) -> None:
        self.source = source
        self.left = limit
        self.stopped = stopped
        self.deadline = time.monotonic() + UNPACK_TIMEOUT_S

    def check(self) -> None:
        if self.stopped.is_set():
            raise BadBundle("the agent is stopping")
        if time.monotonic() > self.deadline:
            raise BadBundle("unpacking the bundle took too long")

    def read(self, size: int = -1) -> bytes:
        self.check()
        data = self.source.read(size)
        self.left -= len(data)
        if self.left < 0:
            raise BadBundle("the bundle unpacks to more than this machine accepts")
        return data


def _parts(member: tarfile.TarInfo) -> tuple[str, ...]:
    """The place of ``member`` in the bundle; BadBundle for anything but a plain file or
    directory where the layout has one."""
    if member.issparse() or not (member.isreg() or member.isdir()):
        raise BadBundle("the bundle holds a link or a special file")
    path = PurePosixPath(member.name)
    parts = path.parts
    if path.is_absolute() or ".." in parts or "\x00" in member.name:
        raise BadBundle("the bundle holds a path outside its own directory")
    if len(parts) > MAX_DEPTH:
        raise BadBundle(f"the bundle holds a path deeper than {MAX_DEPTH} directories")
    if not (
        parts[:1] in ((), (SNAPSHOT,))
        or (member.isdir() and parts == (REVIEW,))
        or (member.isreg() and len(parts) == 2 and parts[0] == REVIEW)
        or (member.isreg() and parts in ((PROMPT,), (SCHEMA,)))
    ):
        raise BadBundle("the bundle holds a file that does not belong in it")
    return parts


@contextlib.contextmanager
def _storing(name: str) -> Iterator[None]:
    """Say which path of the bundle the file system refuses, and why: a Mac takes names that
    differ in case or in their Unicode form for one, and holds no name that is not UTF-8."""
    shown = clean_text(name.encode("utf-8", "replace").decode("utf-8"))[:200]
    try:
        yield
    except FileExistsError:
        raise BadBundle(
            f"two paths in the bundle collide on this machine's file system: {shown}"
        ) from None
    except OSError as exc:
        if exc.errno not in (errno.ENAMETOOLONG, errno.EILSEQ, errno.EINVAL):
            raise
        raise BadBundle(f"this machine's file system cannot hold the name {shown}") from None


def _extract(archive: Path, into: Path, stopped: threading.Event) -> None:
    made: set[tuple[str, ...]] = {()}
    files = 0
    with gzip.open(archive) as plain:
        capped = _Capped(plain, MAX_UNPACKED_BYTES, stopped)
        # "r|": read once from front to back, never seeking.
        with tarfile.open(fileobj=capped, mode="r|") as tar:  # type: ignore[call-overload]
            for member in tar:
                capped.check()
                parts = _parts(member)
                folder = parts if member.isdir() else parts[:-1]
                # Each directory by itself: a path that implies fifty of them counts fifty.
                for depth in range(1, len(folder) + 1):
                    if folder[:depth] not in made:
                        made.add(folder[:depth])
                        with _storing("/".join(folder[:depth])):
                            into.joinpath(*folder[:depth]).mkdir()
                files += member.isreg()
                if len(made) + files > MAX_ENTRIES:
                    raise BadBundle(
                        f"the bundle holds more than {MAX_ENTRIES} files and directories"
                    )
                if member.isdir():
                    continue
                content = tar.extractfile(member)
                assert content is not None  # a regular file always has content
                # "x": never over a file that is there.
                with _storing(member.name):
                    out = into.joinpath(*parts).open("xb")
                with content, out:
                    shutil.copyfileobj(content, out, CHUNK)


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


# Every control character but the tab and the line feed.
UNWANTED = dict.fromkeys(
    [code for code in (*range(0x20), *range(0x7F, 0xA0)) if chr(code) not in "\t\n"]
)


def _place_text(source: Path, target: Path) -> None:
    """Copy one of Beacon's files as text the reviewer can surely read. A diff quotes the
    repository, and one odd byte in it would make OMP and the guard refuse all of it."""
    with (
        source.open(encoding="utf-8", errors="replace", newline="") as given,
        target.open("w", encoding="utf-8", newline="") as placed,
    ):
        while text := given.read(CHUNK):
            placed.write(text.translate(UNWANTED))


def unpack(archive: Path, into: Path, stopped: threading.Event) -> None:
    """The snapshot, with Beacon's files and the prompt in its ``.review/``, and
    ``schema.json`` from ``archive``, in ``into`` (a directory only the user may open).
    Raises BadBundle."""
    try:
        _extract(archive, into, stopped)
        snapshot, prompt, schema = into / SNAPSHOT, into / PROMPT, into / SCHEMA
        if not snapshot.is_dir():
            raise BadBundle("the bundle holds no snapshot")
        if max(prompt.stat().st_size, schema.stat().st_size) > MAX_PROMPT_BYTES:
            raise BadBundle("the bundle's prompt or schema is too long")
        if not prompt.read_text(encoding="utf-8", errors="replace").strip():
            raise BadBundle("the bundle's prompt is empty")
        about, placed = into / REVIEW, snapshot / REVIEW_IN_SNAPSHOT
        if not (about / DIFF).is_file():
            raise BadBundle(f"the bundle lacks the change to review ({REVIEW}/{DIFF})")
        if not isinstance(json.loads(schema.read_text(encoding="utf-8")), dict):
            raise BadBundle("the bundle's schema is not a JSON object")
        # Asked of the filesystem, which may ignore case: `.OMP` is `.omp` on a Mac.
        for name in (*LEFT_OUT, REVIEW_IN_SNAPSHOT):
            _remove(snapshot / name)
        placed.mkdir()
        for source in [*about.iterdir(), prompt]:  # the prompt last: its name is taken
            _place_text(source, placed / source.name)
            source.unlink()
        about.rmdir()
    except FileNotFoundError:
        raise BadBundle("the bundle lacks its prompt or its schema") from None
    except (OSError, EOFError, ValueError, zlib.error, tarfile.TarError):
        raise BadBundle("the bundle is damaged or cannot be unpacked on this machine") from None
