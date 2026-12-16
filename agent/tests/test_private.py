"""Files and directories only the user may open (``beacon_agent.private``).

POSIX: modes 0600 and 0700. Windows: a protected DACL (nothing inherited
from the parent) granting the user and SYSTEM only, read back through the
Win32 API: those assertions run in the windows-latest CI job.
"""

from __future__ import annotations

import csv
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from beacon_agent.private import private_dir, private_file, write_private

SYSTEM_SID = "S-1-5-18"


def _windows_dacl(path: Path) -> tuple[str, list[list[str]]]:
    """The DACL of ``path`` as SDDL: its flags (``P``: protected) and its
    ACEs, each ``[type, flags, rights, object, inherited object, SID]``
    with the SID in ``S-1-...`` form (SDDL writes well-known ones as
    aliases such as ``SY``)."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]

    se_file_object, dacl_security_information, sddl_revision_1 = 1, 4, 1
    dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    error = advapi32.GetNamedSecurityInfoW(
        str(path),
        se_file_object,
        dacl_security_information,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    assert error == 0, ctypes.FormatError(error)
    text = ctypes.c_void_p()
    try:
        ok = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor, sddl_revision_1, dacl_security_information, ctypes.byref(text), None
        )
        assert ok, ctypes.FormatError(ctypes.get_last_error())
        sddl = ctypes.wstring_at(text.value)
    finally:
        kernel32.LocalFree(descriptor)
        kernel32.LocalFree(text)

    def full_sid(sid: str) -> str:
        binary, readable = ctypes.c_void_p(), ctypes.c_void_p()
        assert advapi32.ConvertStringSidToSidW(sid, ctypes.byref(binary))
        try:
            assert advapi32.ConvertSidToStringSidW(binary, ctypes.byref(readable))
            value = ctypes.wstring_at(readable.value)
        finally:
            kernel32.LocalFree(binary)
            kernel32.LocalFree(readable)
        return value

    parsed = re.fullmatch(r"D:([A-Z]*)((?:\([^)]*\))*)", sddl)
    assert parsed is not None, sddl
    aces = [ace.split(";") for ace in re.findall(r"\(([^)]*)\)", parsed.group(2))]
    for ace in aces:
        ace[5] = full_sid(ace[5])
    return parsed.group(1), aces


def _windows_user_sid() -> str:
    """The SID of the user running the tests, as Windows itself reports it."""
    out = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True
    ).stdout
    return next(csv.reader(out.splitlines()))[1]


def _flags(text: str) -> set[str]:
    """SDDL ACE flags are two-letter codes run together: ``OICI``."""
    return {text[i : i + 2] for i in range(0, len(text), 2)}


def _dacl_flags(text: str) -> set[str]:
    """The DACL's own flags, run together and not all two letters: ``P`` (protected), ``AI``
    (auto-inherited), ``AR``, ``NO_ACCESS_CONTROL``."""
    flags = re.findall(r"NO_ACCESS_CONTROL|AI|AR|P", text)
    assert "".join(flags) == text, text
    return set(flags)


def assert_private(path: Path) -> None:
    """Only the user may open ``path`` (and, on Windows, SYSTEM)."""
    if sys.platform != "win32":
        expected = 0o700 if path.is_dir() else 0o600
        assert stat.S_IMODE(path.stat().st_mode) == expected, path
        return
    dacl_flags, aces = _windows_dacl(path)
    assert "P" in _dacl_flags(dacl_flags), f"{path}: inherits its parent's ACL ({dacl_flags!r})"
    assert {ace[5] for ace in aces} == {_windows_user_sid(), SYSTEM_SID}, (path, aces)
    for ace_type, ace_flags, rights, *_ in aces:
        assert ace_type == "A", (path, aces)  # allow; no deny ACE is needed
        assert rights == "FA", (path, aces)
        # Directories pass the same ACEs on to what is created inside them.
        assert _flags(ace_flags) == ({"OI", "CI"} if path.is_dir() else set()), (path, aces)


def test_write_private_replaces_the_file_and_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "agent" / "state.json"
    write_private(target, "first")
    write_private(target, "second")
    assert target.read_text(encoding="utf-8") == "second"
    assert sorted(p.name for p in target.parent.iterdir()) == ["state.json"]
    assert_private(target)
    assert_private(target.parent)


def test_private_file_creates_then_appends(tmp_path: Path) -> None:
    target = tmp_path / "actions.jsonl"
    for line in (b"one\n", b"two\n"):
        with os.fdopen(private_file(target), "ab") as handle:
            handle.write(line)
    assert target.read_bytes() == b"one\ntwo\n"
    assert_private(target)


def test_a_new_private_file_must_not_exist_yet(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.write_text("someone else's")
    with pytest.raises(FileExistsError):
        private_file(target, new=True)
    assert target.read_text() == "someone else's"


def test_private_dir_creates_parents_and_accepts_an_existing_directory(tmp_path: Path) -> None:
    runs = tmp_path / "a" / "b" / "runs"
    private_dir(runs)
    private_dir(runs)
    assert runs.is_dir()
    assert_private(runs)


def test_private_dir_refuses_a_file_in_its_place(tmp_path: Path) -> None:
    (tmp_path / "runs").write_text("")
    with pytest.raises(FileExistsError):
        private_dir(tmp_path / "runs")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL inheritance")
def test_a_shared_parent_directory_grants_nothing(tmp_path: Path) -> None:
    """``BEACON_AGENT_HOME`` in a directory every user may read (Everyone,
    inherited by what is created inside): the agent's files still are not."""
    shared = tmp_path / "shared"
    shared.mkdir()
    subprocess.run(["icacls", str(shared), "/grant", "*S-1-1-0:(OI)(CI)F"], check=True)
    home = shared / "agent"
    write_private(home / "results.json", "[]")
    with os.fdopen(private_file(home / "actions.jsonl"), "ab") as handle:
        handle.write(b"{}\n")
    for path in (home, home / "results.json", home / "actions.jsonl"):
        assert_private(path)
