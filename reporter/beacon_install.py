"""Beacon reporter: `install` and `uninstall`, the one-time setup of a machine.

Kept out of beacon_reporter.py so that the hook's hot path (`report`, run on every tool
call) does not load it: beacon_reporter.py imports this module only for these two commands.
Unlike the hook, setup is allowed to be loud and to fail with a message (``InstallError``).

`install` copies the reporter's files into ~/.beacon, trades the enrollment token for this
machine's own credential, and adds one hook entry per hook type to ~/.claude/settings.json
without touching anything else in it. `uninstall` removes exactly those entries, and stops
the wake-up watcher. `install --omp` (opt-in) also sets up omp (oh-my-pi); see
beacon_reporter.py's docstring.

Standard library only, Python 3.9, like the rest of the reporter.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# The reporter's HTTP helper and platform fields are reached through the module, so that what
# a test sets on it is what `enroll` uses.
import beacon_reporter
from beacon_reporter import (
    DEFAULT_TARGET_DIR,
    HOME,
    HOOK_SCRIPT_NAME,
    HOOK_STATUS,
    HOOK_TIMEOUT_SECONDS,
    WAKE_RUN_DIR,
    InstallError,
    private_dir,
    wake_module,
    write_atomic,
    write_private,
)

# This module: copied too, so that `uninstall` runs from ~/.beacon.
INSTALL_MODULE_FILE = "beacon_install.py"
LEDGER_CLI_FILES = ("beacon_log.py", "beacon-log.sh")
# omp (oh-my-pi) is reported by an extension: its source of truth is kept in ~/.beacon and installed
# into omp's extensions directory under the name omp discovers it by.
OMP_EXTENSION_SOURCE = "beacon-omp.ts"
OMP_EXTENSION_TARGET = "beacon.ts"
OMP_MCP_SERVER = "beacon"
# omp's own rule for a profile name; omp refuses to start with any other ("Invalid OMP profile").
OMP_PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
OMP_RESERVED_NAME = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.IGNORECASE)
WAKE_MODULE_FILE = "beacon_wake.py"


def _home_relative(path: Path) -> str:
    """How a path is written into settings.json: `~/...` when that is safe
    to leave unquoted, else a shell-quoted absolute path."""
    text = str(path)
    home = str(HOME)
    if text.startswith(home + os.sep):
        short = "~" + text[len(home) :]
        if all(c.isalnum() or c in "._-/~" for c in short):
            return short
    if all(c.isalnum() or c in "._-/" for c in text):
        return text
    return _shell_quote(text)


def _is_beacon_entry(entry: object, hook_script: Path) -> bool:
    """True only for a hook entry that runs *this* installed hook script.

    Matching on the exact script path (in any of its spellings) means
    uninstall never removes wiring somebody else added.
    """
    if not isinstance(entry, dict) or entry.get("type") != "command":
        return False
    command = entry.get("command")
    if not isinstance(command, str):
        return False
    spellings = {str(hook_script), _home_relative(hook_script)}
    text = str(hook_script)
    if text.startswith(str(HOME) + os.sep):
        rest = text[len(str(HOME)) :]
        spellings.update({"~" + rest, "$HOME" + rest})
    return any(spelling in command for spelling in spellings)


def strip_beacon_entries(settings: dict[str, Any], hook_script: Path) -> int:
    """Remove every hook entry that runs `hook_script`, in place.

    Empty matcher groups and hook types emptied by the removal are pruned too,
    so install followed by uninstall leaves settings.json as it was.
    """
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0
    removed_total = 0
    for hook_type in list(hooks):
        groups = hooks[hook_type]
        if not isinstance(groups, list):
            continue
        removed_here = 0
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                kept_groups.append(group)
                continue
            kept = [e for e in group["hooks"] if not _is_beacon_entry(e, hook_script)]
            dropped = len(group["hooks"]) - len(kept)
            if dropped == 0:
                kept_groups.append(group)
                continue
            removed_here += dropped
            # Keep a group that still has hooks, or other keys (a matcher).
            if kept or len(group) > 1:
                group["hooks"] = kept
                kept_groups.append(group)
        if removed_here:
            removed_total += removed_here
            if kept_groups:
                hooks[hook_type] = kept_groups
            else:
                del hooks[hook_type]
    if removed_total and not hooks:
        del settings["hooks"]
    return removed_total


def add_beacon_entries(settings: dict[str, Any], hook_script: Path) -> list[str]:
    """Add one entry per hook type, each in its own matcher group, so no
    existing object is edited. Returns the hook types that were skipped."""
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError('"hooks" in settings.json is not an object; refusing to rewrite it.')
    skipped = []
    command = _home_relative(hook_script)
    for hook_type in HOOK_STATUS:
        groups = hooks.setdefault(hook_type, [])
        if not isinstance(groups, list):
            skipped.append(hook_type)
            continue
        groups.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{command} {hook_type}",
                        "timeout": HOOK_TIMEOUT_SECONDS,
                    }
                ]
            }
        )
    return skipped


def read_settings(path: Path) -> dict[str, Any]:
    if not path.exists() or path.stat().st_size == 0:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InstallError(f"{path} is not valid JSON ({exc}); refusing to rewrite it.") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path} does not contain a JSON object; refusing to rewrite it.")
    return data


def write_settings(path: Path, settings: dict[str, Any]) -> None:
    # ensure_ascii=False keeps existing non-ASCII text as itself, so the only
    # visible change in a diff is the added entries.
    write_atomic(path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n", 0o600)


def backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = path.with_name(f"{path.name}.beacon-backup-{stamp}")
    counter = 1
    while dest.exists():
        dest = path.with_name(f"{path.name}.beacon-backup-{stamp}.{counter}")
        counter += 1
    shutil.copy2(path, dest)
    return dest


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def merge_env_file(path: Path, values: dict[str, str]) -> None:
    """Set `values` in the env file (shell syntax, sourced by beacon-hook.sh),
    keeping every other line, such as the user's own settings and comments."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in values:
            seen.add(key)
            out.append(f"{key}={_shell_quote(values[key])}")
        else:
            out.append(line)
    if not out:
        out = ["# Beacon reporter settings for this machine. Mode 0600; holds a credential."]
    out += [f"{key}={_shell_quote(value)}" for key, value in values.items() if key not in seen]
    write_private(path, "\n".join(out) + "\n")


def copy_into(src: Path, dst: Path) -> None:
    if not src.is_file():
        raise InstallError(
            f"{src} not found; keep beacon_reporter.py and {HOOK_SCRIPT_NAME} together."
        )
    if not (dst.exists() and src.resolve() == dst.resolve()):
        shutil.copyfile(src, dst)
    dst.chmod(0o700)


def enroll(beacon_url: str, enroll_token: str, machine: str) -> str:
    """Trade a one-time enrollment token for this machine's reporter token."""
    body = {
        "token": enroll_token,
        "machine": machine,
        "hostname": socket.gethostname(),
        **beacon_reporter.platform_fields(),
    }
    try:
        _, raw = beacon_reporter._request("POST", f"{beacon_url}/enroll", body)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise InstallError(f"Beacon refused the enrollment ({exc.code}): {detail}") from exc
    data = json.loads(raw)
    token = data.get("token") if isinstance(data, dict) else None
    if not token:
        raise InstallError(f"{beacon_url}/enroll returned no token")
    return str(token)


def verify(beacon_url: str, token: str, machine: str) -> None:
    """Prove the credential works, because a hook never will say: the report
    path swallows every error, so a broken setup is just an empty board."""
    try:
        _, raw = beacon_reporter._request("GET", f"{beacon_url}/machine", token=token)
        name = json.loads(raw).get("machine")
    except Exception as exc:
        raise InstallError(f"installed, but Beacon does not accept the credential: {exc}") from exc
    if name != machine:
        raise InstallError(f"installed, but the credential is for {name!r}, not {machine!r}")
    print(f"Verified: {beacon_url} accepts this machine as {machine!r}.")


# --- omp (oh-my-pi): opt-in, `install --omp` ----------------------------------
#
# Nothing here runs unless `--omp` is given (install) or finds something of ours (uninstall).


def omp_agent_dir(explicit: str | None = None, env: Any = None) -> Path:
    """omp's user-level config directory, by omp's own rules (its docs: "Configuration Discovery").

    ``--omp-dir`` wins. Otherwise the profile decides (``OMP_PROFILE``, else ``PI_PROFILE``;
    ``default`` or empty is the default profile): a named profile lives in
    ``<root>/profiles/<name>/agent``, the default profile in ``<root>/agent``, and only the default
    profile honours ``PI_CODING_AGENT_DIR``. ``<root>`` is ``~/.omp`` unless ``PI_CONFIG_DIR``
    names another directory, which omp always takes as relative to the home. XDG relocation only
    moves omp's data, state and cache, not this directory.
    """
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ if env is None else env
    # omp joins PI_CONFIG_DIR to the home even when it is absolute (Node's path.join); Path's
    # `/` would let an absolute value replace the home instead.
    root = HOME / (env.get("PI_CONFIG_DIR") or ".omp").lstrip("/")
    profile = env["OMP_PROFILE"] if "OMP_PROFILE" in env else env.get("PI_PROFILE", "")
    profile = profile.strip()
    if profile and profile != "default":
        # omp's rule also keeps the name one path component inside <root>/profiles.
        if (
            not OMP_PROFILE_NAME.fullmatch(profile)
            or profile.endswith(".")
            or OMP_RESERVED_NAME.fullmatch(profile)
        ):
            raise InstallError(f"{profile!r} is not a profile name omp accepts; pass --omp-dir.")
        return root / "profiles" / profile / "agent"
    if env.get("PI_CODING_AGENT_DIR"):
        return Path(env["PI_CODING_AGENT_DIR"]).expanduser()
    return root / "agent"


def omp_token_path(target_dir: Path) -> Path:
    """Where this machine's token is, spelled the same way at install and uninstall."""
    return Path(os.path.abspath(target_dir / "token"))


def omp_header_command(token_file: Path) -> str:
    """A shell command that prints exactly ``Bearer <token>`` and nothing else, from any
    directory. omp runs a header value that starts with ``!`` and uses its trimmed output, so the
    token never lands in mcp.json. A missing or empty token file fails the command: omp then
    leaves the header out instead of sending ``Bearer`` with nothing after it."""
    path = _shell_quote(str(token_file))
    return f't=$(cat {path} 2>/dev/null) && [ -n "$t" ] && printf \'Bearer %s\' "$t"'


def omp_mcp_entry(beacon_url: str, token_file: Path) -> dict[str, Any]:
    return {
        "type": "http",
        "url": f"{beacon_url}/mcp",
        "headers": {"Authorization": "!" + omp_header_command(token_file)},
    }


def _is_beacon_mcp_entry(entry: object, token_file: Path) -> bool:
    """True for an MCP entry this installer wrote: the same three keys, and the header command
    for this machine's token. The URL is not compared, so a re-install against a moved Beacon
    still recognises it; an entry somebody edited (an extra key) is theirs."""
    if not isinstance(entry, dict) or set(entry) != {"type", "url", "headers"}:
        return False
    wanted = {"Authorization": "!" + omp_header_command(token_file)}
    return entry["type"] == "http" and isinstance(entry["url"], str) and entry["headers"] == wanted


def _omp_mcp_state(path: Path, token_file: Path) -> tuple[dict[str, Any], dict[str, Any], Any]:
    """mcp.json, its ``mcpServers`` and our current entry (None if absent). Raises when the file
    cannot be edited without risking the user's own content."""
    doc = read_settings(path)
    servers = doc.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise InstallError(f'"mcpServers" in {path} is not an object; refusing to rewrite it.')
    current = servers.get(OMP_MCP_SERVER)
    if current is not None and not _is_beacon_mcp_entry(current, token_file):
        raise InstallError(
            f"{path} already has an MCP server named {OMP_MCP_SERVER!r} that this installer did "
            "not write; rename or remove it, then run the install again."
        )
    return doc, servers, current


def _json_indent(path: Path) -> str | int:
    """The file's own indentation (omp writes tabs), so the diff shows only our entry."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line[:1] == "\t":
                return "\t"
            if line[:1] == " ":
                return len(line) - len(line.lstrip(" "))
    return 2


def _check_writable_dir(directory: Path) -> None:
    """Raise unless ``directory`` is, or can be created as, a directory this user can write in."""
    existing = directory
    while not os.path.lexists(existing):
        existing = existing.parent
    if not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
        raise InstallError(
            f"{existing} is not a directory this user can write to, and omp's files go there."
        )


def omp_preflight(source_dir: Path, target_dir: Path, omp_dir: Path) -> None:
    """Everything that can make the omp part fail, checked before the install changes anything
    (the enrollment token is single use, so failing after it would cost a new one)."""
    if not (source_dir / OMP_EXTENSION_SOURCE).is_file():
        raise InstallError(
            f"{OMP_EXTENSION_SOURCE} is not available: this Beacon server is older than its omp "
            "support. Update Beacon, or install without --omp."
        )
    # The extension always runs ~/.beacon/beacon-hook.sh; installed anywhere else, omp would
    # report nothing.
    if target_dir.resolve() != DEFAULT_TARGET_DIR.resolve():
        raise InstallError(
            f"--omp needs the default --target-dir ({DEFAULT_TARGET_DIR}): omp's extension runs "
            "the hook script from there."
        )
    _omp_mcp_state(omp_dir / "mcp.json", omp_token_path(target_dir))
    _check_writable_dir(omp_dir)
    _check_writable_dir(omp_dir / "extensions")


def install_omp(source_dir: Path, target_dir: Path, omp_dir: Path, beacon_url: str) -> list[str]:
    """Install the extension and the MCP entry; the lines to print."""
    source = source_dir / OMP_EXTENSION_SOURCE
    known = target_dir / OMP_EXTENSION_SOURCE
    previous = known.read_bytes() if known.is_file() else None
    wanted = source.read_bytes()

    lines = []
    extension = omp_dir / "extensions" / OMP_EXTENSION_TARGET
    current = extension.read_bytes() if extension.is_file() else None
    if current == wanted:
        lines.append(f"omp: extension {extension} is already up to date.")
    else:
        # An earlier Beacon copy is simply replaced (that is the update path); anything else is
        # somebody's own file under our name, so it is kept next to it.
        saved = backup(extension) if current is not None and current != previous else None
        extension.parent.mkdir(parents=True, exist_ok=True)
        _replace_with_copy(source, extension, 0o644)
        lines.append(f"omp: extension installed as {extension} (copy of {known}).")
        if saved:
            lines.append(f"omp: the file that was there is kept as {saved}")
    # The copy uninstall compares with changes only now: if the line above failed, the old copy
    # still matches the extension that is installed.
    copy_into(source, known)

    token_file = omp_token_path(target_dir)
    mcp_path = omp_dir / "mcp.json"
    doc, servers, existing = _omp_mcp_state(mcp_path, token_file)
    entry = omp_mcp_entry(beacon_url, token_file)
    if existing == entry:
        lines.append(f"omp: MCP server {OMP_MCP_SERVER!r} in {mcp_path} is already up to date.")
    else:
        servers[OMP_MCP_SERVER] = entry
        saved = backup(mcp_path)
        write_json(mcp_path, doc)
        lines.append(f"omp: MCP server {OMP_MCP_SERVER!r} written to {mcp_path}, no token in it.")
        if saved:
            lines.append(f"omp: previous {mcp_path.name} saved as {saved}")
    lines.append("omp: start a new omp session to report to Beacon.")
    return lines


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Write the file the way it was laid out (omp's own files use tabs), 0600 when new."""
    text = json.dumps(data, indent=_json_indent(path), ensure_ascii=False) + "\n"
    write_atomic(path, text, 0o600)


def _replace_with_copy(src: Path, dst: Path, mode: int) -> None:
    """Copy byte for byte through a temp file, so omp never loads half an extension."""
    fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=dst.name + ".", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copyfile(src, tmp)
        tmp.chmod(mode)
        os.replace(tmp, dst)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def uninstall_omp(target_dir: Path, omp_dir: Path) -> list[str]:
    """Remove what `install --omp` added and can still be recognised as its own: the extension
    when it is byte for byte the copy kept in ~/.beacon, the MCP entry when it is the one written
    here. Anything edited since stays, and is said so."""
    lines = []
    extension = omp_dir / "extensions" / OMP_EXTENSION_TARGET
    known = target_dir / OMP_EXTENSION_SOURCE
    if extension.is_file():
        if known.is_file() and extension.read_bytes() == known.read_bytes():
            extension.unlink()
            lines.append(f"Removed the omp extension {extension}.")
        else:
            lines.append(
                f"Left {extension} alone: it is not the copy Beacon installed (or that copy "
                f"in {target_dir} is gone)."
            )

    mcp_path = omp_dir / "mcp.json"
    try:
        doc = read_settings(mcp_path)
    except InstallError as exc:
        return [*lines, f"Left {mcp_path} alone: {exc}"]
    servers = doc.get("mcpServers")
    current = servers.get(OMP_MCP_SERVER) if isinstance(servers, dict) else None
    if current is None:
        return lines
    if not _is_beacon_mcp_entry(current, omp_token_path(target_dir)):
        return [*lines, f"Left the MCP server {OMP_MCP_SERVER!r} in {mcp_path} alone: not ours."]
    del servers[OMP_MCP_SERVER]
    if not servers:
        del doc["mcpServers"]
    saved = backup(mcp_path)
    write_json(mcp_path, doc)
    return [*lines, f"Removed the MCP server {OMP_MCP_SERVER!r} from {mcp_path} (backup: {saved})."]


def cmd_install(args: argparse.Namespace) -> None:
    beacon_url = args.beacon_url.rstrip("/")
    target_dir = Path(args.target_dir).expanduser()
    settings_path = Path(args.settings).expanduser()
    machine = args.machine or socket.gethostname()
    source_dir = Path(__file__).resolve().parent
    omp_dir = omp_agent_dir(args.omp_dir) if args.omp else None
    if omp_dir:
        omp_preflight(source_dir, target_dir, omp_dir)

    # Only this user may open it (0700, or a private ACL on Windows): the token lives here, which
    # is why settings.json never holds it.
    private_dir(target_dir)
    reporter_dst = target_dir / "beacon_reporter.py"
    hook_dst = target_dir / HOOK_SCRIPT_NAME
    copy_into(source_dir / "beacon_reporter.py", reporter_dst)
    copy_into(source_dir / INSTALL_MODULE_FILE, target_dir / INSTALL_MODULE_FILE)
    copy_into(source_dir / HOOK_SCRIPT_NAME, hook_dst)
    # The ledger CLI and the wake-up watcher ship with the reporter; an older
    # download without them still installs the hooks.
    for name in (*LEDGER_CLI_FILES, WAKE_MODULE_FILE):
        if (source_dir / name).is_file():
            copy_into(source_dir / name, target_dir / name)

    token = enroll(beacon_url, args.enroll_token, machine)
    token_file = target_dir / "token"
    write_private(token_file, token + "\n")

    env = {
        "BEACON_URL": beacon_url,
        "BEACON_MACHINE": machine,
        "BEACON_TOKEN_FILE": str(token_file),
    }
    if os.environ.get("BEACON_TLS_ALLOW_LEGACY_CA"):
        # Needed for enrollment, so it will be needed by every hook too.
        env["BEACON_TLS_ALLOW_LEGACY_CA"] = os.environ["BEACON_TLS_ALLOW_LEGACY_CA"]
    merge_env_file(target_dir / "env", env)

    settings = read_settings(settings_path)
    saved = backup(settings_path)
    replaced = strip_beacon_entries(settings, hook_dst)  # re-install never duplicates
    skipped = add_beacon_entries(settings, hook_dst)
    write_settings(settings_path, settings)

    print(f"Installed Beacon's reporter into {target_dir} as machine {machine!r}.")
    print(
        f"Hooks: {len(HOOK_STATUS) - len(skipped)} entries in {settings_path}"
        + (f" (replacing {replaced} from a previous install)" if replaced else "")
    )
    if skipped:
        print(f"  Skipped (existing value is not a list): {', '.join(skipped)}")
    if saved:
        print(f"Previous settings saved as {saved}")
    if omp_dir:
        for line in install_omp(source_dir, target_dir, omp_dir, beacon_url):
            print(line)
    verify(beacon_url, token, machine)
    print("New Claude Code sessions will report to Beacon.")
    if (target_dir / "beacon-log.sh").is_file():
        print(f"Agent ledger CLI: {target_dir / 'beacon-log.sh'} (alias it as beacon-log)")
    print(f"To undo: python3 {reporter_dst} uninstall")


def cmd_uninstall(args: argparse.Namespace) -> None:
    target_dir = Path(args.target_dir).expanduser()
    settings_path = Path(args.settings).expanduser()
    settings = read_settings(settings_path)
    removed = strip_beacon_entries(settings, target_dir / HOOK_SCRIPT_NAME)
    if removed:
        saved = backup(settings_path)
        write_settings(settings_path, settings)
        print(f"Removed {removed} Beacon hook entries from {settings_path} (backup: {saved}).")
    else:
        print(f"No Beacon hook entries in {settings_path}; nothing changed.")
    # omp is opt-in, so this finds nothing on a machine that never used it. A profile or a
    # directory other than the default is found the way install found it (--omp-dir, the
    # environment). A problem there never stops the rest of the uninstall.
    try:
        omp_lines = uninstall_omp(target_dir, omp_agent_dir(args.omp_dir))
    except InstallError as exc:
        omp_lines = [f"omp was not checked: {exc}"]
    for line in omp_lines:
        print(line)
    # The wake-up watcher leaves by itself once its directory is gone; waited for here so that
    # nothing of Beacon runs after an uninstall. beacon_wake.py goes too: a session that is
    # already running keeps calling its hooks, and without the module they remember nothing and
    # start no watcher (`install` brings it back).
    wake = wake_module()
    if wake is not None:
        removed_run_dir = wake.stop(WAKE_RUN_DIR)
    else:  # no watcher can run without beacon_wake.py; only its files may be left
        removed_run_dir = WAKE_RUN_DIR.exists()
        shutil.rmtree(WAKE_RUN_DIR, ignore_errors=True)
    if removed_run_dir:
        print(f"Stopped waking idle sessions and removed {WAKE_RUN_DIR}.")
    wake_file = target_dir / WAKE_MODULE_FILE
    if wake_file.is_file():
        wake_file.unlink()
        print(f"Removed {wake_file}.")
    print(f"{target_dir} was left in place; delete it to remove the credential too.")
