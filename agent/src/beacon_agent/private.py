"""Files and directories only this user may open, on every OS.

Everything the agent writes (the action log, the result cache, the session
list, the status file, the headless runs' output) holds prompts, results
and paths that are the user's business: no other local user may read it.

* POSIX: files are created with mode 0600, directories with 0700.
* Windows: a mode means nothing there (``os.chmod`` only sets the
  read-only bit) and a new file takes its directory's ACL, which outside
  the user's profile (``BEACON_AGENT_HOME``) may let every user in. So
  each file and directory is created with an ACL of its own that inherits
  nothing; see ``beacon_agent.winacl`` for who it lets in and why.

Either way the permissions are given when the file is created, never
narrowed afterwards, so there is no moment when someone else could open
it. As with ``open(..., mode)``, a file or directory that already exists
keeps the permissions it has.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

if sys.platform == "win32":
    from beacon_agent import winacl


def private_dir(path: Path) -> None:
    """``mkdir -p path``: ``path`` itself, if this creates it, only the user
    may open; its parents get the usual permissions, as with
    ``Path.mkdir(parents=True)``. An existing directory is fine."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        winacl.create_dir(path)
    else:
        path.mkdir(mode=0o700, exist_ok=True)


def private_file(path: Path, *, new: bool = False) -> int:
    """A file descriptor for appending to ``path`` (wrap it with
    ``os.fdopen``). A missing file is created so that only the user may
    open it; with ``new``, the file must not exist yet (``FileExistsError``)."""
    if sys.platform == "win32":
        return winacl.create_file(path, new=new)
    # O_APPEND: every write goes to the end, even with two writers. The
    # mode applies only when the file is created.
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | (os.O_EXCL if new else 0)
    return os.open(path, flags, 0o600)


def write_private(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (a private temp file beside it,
    then a rename), in a directory only the user may open (if this creates
    it). A reader sees the old content or the new, never half of it."""
    private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    fd = private_file(tmp, new=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if sys.platform != "win32":
            os.chmod(tmp, 0o600)  # exactly 0600, whatever the umask took away
        # The rename keeps the temp file's permissions, not the old file's.
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
