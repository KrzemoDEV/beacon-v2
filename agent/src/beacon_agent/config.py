"""The agent's settings: ``~/.beacon/agent/config.toml``, written by hand
(see agent/README.md) and read once at start.

Example::

    beacon_url = "https://beacon.example"
    token_file = ""                            # optional; default: "token" beside this file
    allowed_roots = ["/home/me/src"]           # empty: every start is refused
    allowed_tools = ["Read", "Edit", "Bash(npm test *)"]  # empty: any tool rule is refused
    max_concurrent = 2
    reviews = true                              # optional: run code reviews here
    max_reviews = 2                             # at once, beside the sessions
    review_env = []                             # more variables a review's omp may see
    claude_path = "/home/me/.local/bin/claude"  # absolute: services get a tiny PATH
    tmux_path = "/usr/bin/tmux"                 # optional; no tmux, no interactive
    tmux_socket = ""                            # optional `tmux -L` name
    ca_file = ""                                # optional private CA bundle
    tls_allow_legacy_ca = false
    allow_insecure_http = false                 # see below

``token_file`` holds the agent's own credential (``ba_...``), written by
``beacon-agent set-token``. It is never the reporter's ``~/.beacon/token``.

``beacon_url`` must be ``https://``: the socket carries the agent credential
and the commands that start sessions, so on a plain ``http://`` connection
anyone on the network path could read the one and forge the other. Only a
loopback address (Beacon on this machine) is accepted over ``http://``
without ``allow_insecure_http = true``, which is the operator's explicit
choice for a network they trust.

Two environment variables override the file, as for the reporter:
``BEACON_CA_FILE`` and ``BEACON_TLS_ALLOW_LEGACY_CA=1``. ``BEACON_AGENT_HOME``
moves the whole directory (tests use it; nobody else needs to).

``tomllib`` (standard library since 3.11) only reads TOML; ``render()``
below writes a file it can read.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from beacon_agent.private import write_private

DEFAULT_MAX_CONCURRENT = 2
DEFAULT_MAX_REVIEWS = 2
TRUE = ("1", "true", "yes", "on")
TOKEN_PREFIX = "ba_"
REPORTER_PREFIX = "bm_"
TOKEN = re.compile(TOKEN_PREFIX + r"[A-Za-z0-9_-]{1,200}")


class ConfigError(Exception):
    """The config file is missing, unreadable or says something invalid."""


def agent_home() -> Path:
    override = os.environ.get("BEACON_AGENT_HOME")
    return Path(override) if override else Path.home() / ".beacon" / "agent"


def config_path(home: Path | None = None) -> Path:
    return (home or agent_home()) / "config.toml"


@dataclass(frozen=True)
class Config:
    beacon_url: str
    token_file: Path
    home: Path
    allowed_roots: tuple[Path, ...] = ()
    max_concurrent: int = DEFAULT_MAX_CONCURRENT
    claude_path: Path | None = None
    omp_path: Path | None = None
    tmux_path: Path | None = None
    tmux_socket: str = ""
    ca_file: Path | None = None
    tls_allow_legacy_ca: bool = False
    allow_insecure_http: bool = False
    # The tool rules a session may be started with (--allowedTools). A rule
    # Beacon sends must be one of these, exactly; empty: none is accepted.
    allowed_tools: tuple[str, ...] = ()
    # Does this machine run code reviews (review_pull), and how many at once?
    reviews: bool = False
    max_reviews: int = DEFAULT_MAX_REVIEWS
    # Names of variables of the agent's environment that a review's omp gets besides those of
    # its model's provider (actions/review.py): the key of a provider of the user's own, say.
    review_env: tuple[str, ...] = ()
    # How long an interactive session gets to draw its first screen before
    # the prompt is pasted in.
    interactive_ready_s: float = 15.0
    extra: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def ws_url(self) -> str:
        """``https://host/x`` -> ``wss://host/x/api/agent/ws``."""
        base = self.beacon_url.rstrip("/")
        if base.startswith("https://"):
            return "wss://" + base[len("https://") :] + "/api/agent/ws"
        if base.startswith("http://"):
            # nosemgrep: detect-insecure-websocket -- mirrors configured http:// URL, warned
            return "ws://" + base[len("http://") :] + "/api/agent/ws"  # NOSONAR(S5332)
        raise ConfigError(f"beacon_url must start with http:// or https://: {base!r}")

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    @property
    def reviews_dir(self) -> Path:
        return self.home / "reviews"

    @property
    def state_file(self) -> Path:
        return self.home / "state.json"

    @property
    def log_file(self) -> Path:
        return self.home / "actions.jsonl"

    @property
    def results_file(self) -> Path:
        return self.home / "results.json"

    def read_token(self) -> str:
        try:
            token = self.token_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(
                f"cannot read the agent credential {self.token_file}: {exc}; "
                "store one with `beacon-agent set-token`"
            ) from exc
        if token.startswith(REPORTER_PREFIX):
            raise ConfigError(
                f"{self.token_file} holds the reporter's token, which Beacon no longer accepts "
                "from an agent: remove token_file from config.toml, then store the agent's own "
                "credential with `beacon-agent set-token`"
            )
        if not token.startswith(TOKEN_PREFIX):
            raise ConfigError(
                f"{self.token_file} does not hold an agent credential ({TOKEN_PREFIX}...); "
                "store one with `beacon-agent set-token`"
            )
        return token

    def write_token(self, token: str) -> None:
        """Store the agent's credential, readable by this user only."""
        # No other character can be in one, and a line break would end up in a header.
        if not TOKEN.fullmatch(token):
            raise ConfigError(f"that is not an agent credential ({TOKEN_PREFIX}...)")
        try:
            # A config from before the agent had its own credential names the
            # reporter's file: overwriting that would cut the reporter off.
            held = self.token_file.read_bytes() if self.token_file.exists() else b""
            if held.lstrip().startswith(REPORTER_PREFIX.encode()):
                raise ConfigError(
                    f"{self.token_file} is the reporter's token and stays as it is: remove "
                    "token_file from config.toml first"
                )
            write_private(self.token_file, token + "\n")
        except OSError as exc:
            raise ConfigError(f"cannot write {self.token_file}: {exc}") from exc


def _path(value: Any, name: str, *, absolute: bool = True) -> Path | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string")
    path = Path(value).expanduser()
    if absolute and not path.is_absolute():
        raise ConfigError(f"{name} must be an absolute path: {value!r}")
    return path


def load(path: Path | None = None, *, env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    path = path or config_path()
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError:
        raise ConfigError(f"{path} does not exist; create it (see agent/README.md)") from None
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc

    url = raw.get("beacon_url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ConfigError("beacon_url must be an http:// or https:// URL")
    insecure = raw.get("allow_insecure_http", False)
    if not isinstance(insecure, bool):
        raise ConfigError("allow_insecure_http must be true or false")
    if url.startswith("http://") and not insecure and not is_loopback(url):
        raise ConfigError(
            "beacon_url must be https:// (the connection carries the agent credential and "
            "the commands that start sessions); set allow_insecure_http = true only for "
            "a network you trust"
        )
    token_file = _path(raw.get("token_file"), "token_file")
    if token_file is None:
        token_file = path.parent / "token"
    roots_raw = raw.get("allowed_roots", [])
    if not isinstance(roots_raw, list):
        raise ConfigError("allowed_roots must be a list of absolute paths")
    roots: list[Path] = []
    for item in roots_raw:
        root = _path(item, "allowed_roots entry")
        if root is not None:
            roots.append(root)
    tools_raw = raw.get("allowed_tools", [])
    if not isinstance(tools_raw, list) or not all(
        isinstance(rule, str) and rule.strip() for rule in tools_raw
    ):
        raise ConfigError("allowed_tools must be a list of permission rules")
    max_concurrent = raw.get("max_concurrent", DEFAULT_MAX_CONCURRENT)
    if type(max_concurrent) is not int or not 0 <= max_concurrent <= 64:
        raise ConfigError("max_concurrent must be an integer 0-64")
    reviews = raw.get("reviews", False)
    if not isinstance(reviews, bool):
        raise ConfigError("reviews must be true or false")
    max_reviews = raw.get("max_reviews", DEFAULT_MAX_REVIEWS)
    if type(max_reviews) is not int or not 1 <= max_reviews <= 16:
        raise ConfigError("max_reviews must be an integer 1-16")
    review_env = raw.get("review_env", [])
    if not isinstance(review_env, list) or not all(
        isinstance(name, str) and name.strip() for name in review_env
    ):
        raise ConfigError("review_env must be a list of environment variable names")
    socket_name = raw.get("tmux_socket", "")
    if not isinstance(socket_name, str) or not all(c.isalnum() or c in "-_." for c in socket_name):
        raise ConfigError("tmux_socket may hold letters, digits and -_.")
    ready = raw.get("interactive_ready_s", 15.0)
    if isinstance(ready, bool) or not isinstance(ready, (int, float)) or not 0 <= ready <= 120:
        raise ConfigError("interactive_ready_s must be a number 0-120")

    ca_file = _path(env.get("BEACON_CA_FILE") or raw.get("ca_file"), "ca_file")
    legacy = env.get("BEACON_TLS_ALLOW_LEGACY_CA", "").lower() in TRUE or bool(
        raw.get("tls_allow_legacy_ca", False)
    )
    return Config(
        beacon_url=url.rstrip("/"),
        token_file=token_file,
        home=path.parent,
        allowed_roots=tuple(roots),
        max_concurrent=max_concurrent,
        claude_path=_path(raw.get("claude_path"), "claude_path"),
        omp_path=_path(raw.get("omp_path"), "omp_path"),
        tmux_path=_path(raw.get("tmux_path"), "tmux_path"),
        tmux_socket=socket_name,
        ca_file=ca_file,
        tls_allow_legacy_ca=legacy,
        interactive_ready_s=float(ready),
        allow_insecure_http=insecure,
        allowed_tools=tuple(tools_raw),
        reviews=reviews,
        max_reviews=max_reviews,
        review_env=tuple(review_env),
        extra={k: v for k, v in raw.items() if k not in KNOWN_KEYS},
    )


KNOWN_KEYS = frozenset(
    {
        "beacon_url",
        "token_file",
        "allowed_roots",
        "max_concurrent",
        "claude_path",
        "omp_path",
        "tmux_path",
        "tmux_socket",
        "ca_file",
        "tls_allow_legacy_ca",
        "interactive_ready_s",
        "allow_insecure_http",
        "allowed_tools",
        "reviews",
        "max_reviews",
        "review_env",
    }
)


def is_loopback(url: str) -> bool:
    """Does ``url`` name this machine (``localhost`` or a loopback address)?"""
    host = urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _toml_str(value: str) -> str:
    # TOML basic strings use JSON's escaping rules for what we write here
    # (backslashes and quotes), so json.dumps gives a valid TOML string.
    return json.dumps(value)


def render(values: dict[str, Any]) -> str:
    """A config file for ``values`` (strings, bools, ints, lists of strings)."""
    lines = ["# beacon-agent settings, written by `beacon-agent install`.", ""]
    for key, value in values.items():
        if value is None:
            continue
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, int):
            text = str(value)
        elif isinstance(value, str):
            text = _toml_str(value)
        elif isinstance(value, list):
            text = "[" + ", ".join(_toml_str(str(item)) for item in value) + "]"
        else:
            raise TypeError(f"cannot write {key}={value!r}")
        lines.append(f"{key} = {text}")
    return "\n".join(lines) + "\n"
