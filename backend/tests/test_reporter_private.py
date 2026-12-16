"""The reporter's private files (the machine token, ``~/.beacon/env``, the git cache) and its
directory: only the user may open them, on every OS.

POSIX: modes 0600 and 0700. Windows: a protected ACL (nothing inherited from the parent)
granting the user and SYSTEM only, read back through the Win32 API. This file needs nothing but
pytest and the standard library, so CI runs it on Windows without the backend (``reporter-windows``
in ci.yml, with ``--noconftest``).
"""

import argparse
import csv
import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.reporter_helpers import REPORTER_DIR

SYSTEM_SID = "S-1-5-18"


@pytest.fixture(scope="module")
def reporter() -> ModuleType:
    path = REPORTER_DIR / "beacon_reporter.py"
    spec = importlib.util.spec_from_file_location("beacon_reporter_private", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _windows_dacl(path: Path) -> tuple[str, list[list[str]]]:
    """The DACL of ``path`` as SDDL: its flags (``P``: protected) and its ACEs, each ``[type,
    flags, rights, object, inherited object, SID]`` with the SID in ``S-1-...`` form (SDDL writes
    well-known ones as aliases such as ``SY``)."""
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
    (auto-inherited, set by ``SetNamedSecurityInfoW``), ``AR``, ``NO_ACCESS_CONTROL``."""
    flags = re.findall(r"NO_ACCESS_CONTROL|AI|AR|P", text)
    assert "".join(flags) == text, text
    return set(flags)


def _windows_sids(path: Path) -> set[str]:
    return {ace[5] for ace in _windows_dacl(path)[1]}


def assert_private(path: Path) -> None:
    """Only the user may open ``path`` (and, on Windows, SYSTEM), and nothing about that comes
    from the directory it is in."""
    if sys.platform != "win32":
        expected = 0o700 if path.is_dir() else 0o600
        assert path.stat().st_mode & 0o777 == expected, path
        return
    dacl_flags, aces = _windows_dacl(path)
    assert "P" in _dacl_flags(dacl_flags), f"{path}: inherits its parent's ACL ({dacl_flags!r})"
    assert {ace[5] for ace in aces} == {_windows_user_sid(), SYSTEM_SID}, (path, aces)
    for ace_type, ace_flags, rights, *_ in aces:
        assert ace_type == "A", (path, aces)  # allow; no deny ACE is needed
        assert rights == "FA", (path, aces)
        assert "ID" not in _flags(ace_flags), (path, aces)  # not inherited
        # The directory passes the same ACEs on to what is created inside it.
        assert _flags(ace_flags) == ({"OI", "CI"} if path.is_dir() else set()), (path, aces)


def test_a_credential_replaces_a_wider_file_and_leaves_no_temp_file(
    reporter: ModuleType, tmp_path: Path
) -> None:
    """An older install's token, readable by others (0644, or the folder's ACL on Windows), is
    replaced by a private one."""
    token = tmp_path / "token"
    token.write_text("old\n")
    if sys.platform != "win32":
        token.chmod(0o644)

    reporter.write_private(token, "new-token\n")

    assert token.read_text() == "new-token\n"
    assert [p.name for p in tmp_path.iterdir()] == ["token"]
    assert_private(token)


def test_a_private_file_is_new(reporter: ModuleType, tmp_path: Path) -> None:
    taken = tmp_path / "taken"
    taken.write_text("someone else's")
    with pytest.raises(FileExistsError):
        reporter.private_file(taken)
    assert taken.read_text() == "someone else's"


def test_the_beacon_directory_is_made_private_even_if_it_exists(
    reporter: ModuleType, tmp_path: Path
) -> None:
    created = tmp_path / "new" / ".beacon"
    reporter.private_dir(created)
    assert_private(created)

    existing = tmp_path / ".beacon"
    existing.mkdir()
    if sys.platform != "win32":
        existing.chmod(0o755)
    reporter.private_dir(existing)
    assert_private(existing)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL inheritance")
def test_a_shared_parent_directory_grants_nothing(reporter: ModuleType, tmp_path: Path) -> None:
    """``~/.beacon`` and its files in a directory every user may read (Everyone, inherited by
    what is created inside): they still are not readable by others, and what was already inside
    the directory (an older install's files) loses that inherited access too."""
    shared = tmp_path / "shared"
    shared.mkdir()
    subprocess.run(["icacls", str(shared), "/grant", "*S-1-1-0:(OI)(CI)F"], check=True)
    target = shared / ".beacon"
    target.mkdir()
    script = target / "beacon_reporter.py"
    script.write_text("# an older install's copy\n")
    assert "S-1-1-0" in _windows_sids(script)

    reporter.private_dir(target)
    reporter.write_private(target / "token", "bm_secret\n")

    assert_private(target)
    assert_private(target / "token")
    assert _windows_sids(script) == {_windows_user_sid(), SYSTEM_SID}


def test_install_writes_the_token_and_env_private(
    reporter: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole install: the directory, the token and the env file holding it."""
    from tests.reporter_helpers import load_installer

    installer = load_installer(reporter)
    monkeypatch.setattr(installer, "enroll", lambda url, token, machine: "bm_machine-token")
    monkeypatch.setattr(installer, "verify", lambda url, token, machine: None)
    target = tmp_path / ".beacon"
    args = argparse.Namespace(
        beacon_url="https://beacon.invalid",
        enroll_token="be_enroll",
        machine="studio",
        settings=str(tmp_path / ".claude" / "settings.json"),
        target_dir=str(target),
        omp=False,
        omp_dir=None,
    )
    installer.cmd_install(args)

    assert (target / "token").read_text().strip() == "bm_machine-token"
    for path in (target, target / "token", target / "env"):
        assert_private(path)
