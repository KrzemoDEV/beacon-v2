"""Windows: create files and directories that only this user (and SYSTEM)
may open. ``beacon_agent.private`` calls this; nothing else should.

The access list (DACL), in SDDL (the text form Windows has for it), is
``D:P(A;;FA;;;<user SID>)(A;;FA;;;SY)``:

* ``P``: protected. Nothing is inherited from the parent directory, so
  whatever it grants (Users, Everyone) does not reach these files.
* ``(A;;FA;;;<user SID>)``: full access for the user the agent runs as
  (the SID in its own process token).
* ``(A;;FA;;;SY)``: full access for SYSTEM, the OS itself, under which
  backup, antivirus and the search indexer run. Every user profile lets
  it in, and its privileges pass any DACL anyway: leaving it out would
  protect nothing and only break those services.

Administrators are left out. The agent runs as the user (a Scheduled
Task), nothing it does needs them, and an administrator who has to look
must take ownership first, a deliberate step. A directory's entries also
carry ``OICI`` (object and container inherit): a file something else
creates inside it (``beacon-agent reconnect``) gets the same two entries.

The descriptor goes to ``CreateFileW`` / ``CreateDirectoryW`` (their
``SECURITY_ATTRIBUTES`` argument), so the file never exists with any other
ACL. ctypes, not pywin32: the agent's only dependency is websockets.
"""

from __future__ import annotations

import ctypes
import functools
import msvcrt
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

# Windows only. The assert also makes mypy check this module only when it
# checks for win32 (``mypy --platform win32``).
assert sys.platform == "win32"

GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
CREATE_NEW = 1  # fail if it exists
OPEN_ALWAYS = 4  # open, or create if missing
FILE_ATTRIBUTE_NORMAL = 0x80
TOKEN_QUERY = 0x8
TOKEN_USER = 1  # TOKEN_INFORMATION_CLASS: the token's user SID
SDDL_REVISION_1 = 1
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_ALREADY_EXISTS = 183
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

FILE_SDDL = "D:P(A;;FA;;;{user})(A;;FA;;;SY)"
DIR_SDDL = "D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)"


class SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


class SidAndAttributes(ctypes.Structure):
    """``TOKEN_USER``: the user's SID and its attributes."""

    _fields_ = [("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD)]


# Every prototype is declared: without argtypes/restype ctypes passes and
# returns C ints, which cuts 64-bit handles and pointers in half.
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
_kernel32.LocalFree.restype = wintypes.HLOCAL
_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(SecurityAttributes),
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
_kernel32.CreateDirectoryW.restype = wintypes.BOOL
_advapi32.OpenProcessToken.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
]
_advapi32.OpenProcessToken.restype = wintypes.BOOL
_advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_advapi32.GetTokenInformation.restype = wintypes.BOOL
_advapi32.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID)]
_advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.ULONG),
]
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL


def _error(path: Path | None = None) -> OSError:
    """The last Win32 error as the OSError subclass Python would raise
    (``FileExistsError`` for ERROR_FILE_EXISTS, and so on)."""
    code = ctypes.get_last_error()
    return OSError(None, ctypes.FormatError(code), None if path is None else str(path), code)


@functools.cache
def user_sid() -> str:
    """The SID of the user this process runs as, ``S-1-5-21-...``."""
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        raise _error()
    try:
        # First ask how big TOKEN_USER is, then fetch it.
        size = wintypes.DWORD()
        _advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
        if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
            raise _error()
        buffer = ctypes.create_string_buffer(size.value)
        if not _advapi32.GetTokenInformation(token, TOKEN_USER, buffer, size, ctypes.byref(size)):
            raise _error()
    finally:
        _kernel32.CloseHandle(token)
    # The SID points into ``buffer``, which is still alive here.
    sid = SidAndAttributes.from_buffer(buffer).Sid
    text = wintypes.LPVOID()
    if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise _error()
    assert text.value is not None  # set when the call succeeds
    try:
        return ctypes.wstring_at(text.value)
    finally:
        _kernel32.LocalFree(text)


@contextmanager
def _attributes(sddl: str) -> Iterator[SecurityAttributes]:
    """``SECURITY_ATTRIBUTES`` holding the descriptor ``sddl`` describes;
    the handle it is used for is not inherited by child processes."""
    descriptor = wintypes.LPVOID()
    if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl.format(user=user_sid()), SDDL_REVISION_1, ctypes.byref(descriptor), None
    ):
        raise _error()
    try:
        yield SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor.value, False)
    finally:
        _kernel32.LocalFree(descriptor)


def create_file(path: Path, *, new: bool) -> int:
    """A file descriptor for appending to ``path``, created private if
    missing (``new``: it must not exist). An existing file keeps its ACL:
    ``OPEN_ALWAYS`` ignores the descriptor when it opens one."""
    with _attributes(FILE_SDDL) as attributes:
        # Shared for reading and writing, as Python's own open() shares.
        handle = _kernel32.CreateFileW(
            str(path),
            GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            ctypes.byref(attributes),
            CREATE_NEW if new else OPEN_ALWAYS,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        # Read the error now: freeing the descriptor may overwrite it.
        if handle == INVALID_HANDLE_VALUE:
            raise _error(path)
    try:
        # O_APPEND: the C runtime moves to the end before every write.
        return msvcrt.open_osfhandle(handle, os.O_APPEND)
    except BaseException:
        _kernel32.CloseHandle(handle)
        raise


def create_dir(path: Path) -> None:
    """Create the directory ``path`` (its parent must exist) private; an
    existing directory is left as it is."""
    with _attributes(DIR_SDDL) as attributes:
        if _kernel32.CreateDirectoryW(str(path), ctypes.byref(attributes)):
            return
        error = _error(path)  # before the descriptor is freed
    if error.winerror == ERROR_ALREADY_EXISTS and path.is_dir():
        return
    raise error
