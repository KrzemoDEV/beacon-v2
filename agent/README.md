# beacon-agent

The machine agent: it runs on a machine you connected to Beacon, opens one outbound WebSocket to
Beacon and, when Beacon asks, lists, starts, feeds and stops Claude Code sessions on this machine.
If you switch it on, it also runs code reviews of pull requests with OMP.
It never listens on a port. How it fits into Beacon, the protocol and the safety model:
[`docs/agent.md`](../docs/agent.md).

Nothing happens until four things are true: Beacon runs with `BEACON_AGENT_ENABLED=true`, the
machine's agent switch is on in Beacon, the agent holds a credential issued for the machine, and
`allowed_roots` below names the directories sessions may start in. `allowed_tools` decides which tool rules a session may be given.

## Requirements

- Python 3.11 or newer (`tomllib`, `asyncio.TaskGroup`); one dependency, `websockets`.
- The Beacon reporter installed on this machine, which enrolls it. The agent has a credential of its
  own and never uses the reporter's token.
- Claude Code, with `--session-id` (older versions get no headless sessions; `beacon-agent check`
  and the log say why).
- For code reviews: a current OMP (macOS and Linux only), logged in to the providers whose models
  Beacon may name. tmux is not needed.
- For interactive sessions: tmux 3 or newer (macOS and Linux only).

## Install

From a checkout of this repository, with [uv](https://docs.astral.sh/uv/) (or pipx):

```bash
uv tool install ./agent          # puts beacon-agent on your PATH
```

Then write `~/.beacon/agent/config.toml`:

```toml
beacon_url = "https://beacon.example"           # https://; see allow_insecure_http
allowed_roots = ["/home/<user>/src"]            # empty: every start is refused
allowed_tools = ["Read", "Edit", "Bash(npm test *)"]  # empty: any tool rule is refused
max_concurrent = 2
claude_path = "/home/<user>/.local/bin/claude"  # absolute: services get a tiny PATH
omp_path = ""                                   # optional absolute path to omp (interactive sessions, reviews)
reviews = false                                 # true: Beacon may run code reviews here, with omp_path
max_reviews = 2                                 # how many at once, beside max_concurrent sessions
review_env = []                                 # more environment variables a review's omp may see
tmux_path = "/usr/bin/tmux"                     # optional; without it, no interactive sessions
tmux_socket = ""                                # optional `tmux -L` server name
ca_file = ""                                    # optional private CA bundle
tls_allow_legacy_ca = false
interactive_ready_s = 15                        # how long claude gets to draw its screen
allow_insecure_http = false
```

`beacon_url` must be `https://`. Plain `http://` is accepted for a loopback address (Beacon on this
machine) or with `allow_insecure_http = true`, which you set only for a network you trust: the
connection carries the agent's credential and the commands that start sessions. `BEACON_CA_FILE` and
`BEACON_TLS_ALLOW_LEGACY_CA=1` in the environment override the two TLS settings, as for the
reporter.

Then give the agent its credential. Issue one where Beacon runs (it is printed once), and paste it on
this machine:

```bash
docker compose exec app beacon-agent-credential issue <machine>   # where Beacon runs
beacon-agent set-token                                            # here; also reads a pipe
```

`set-token` writes `token` beside `config.toml` (`token_file` names another place) and makes a waiting
agent connect at once, so replacing the credential needs no restart. What revoking does, and how to
upgrade an agent that still uses the reporter's token:
[`docs/agent.md`](../docs/agent.md#the-agents-credential).

`allowed_tools` lists the permission rules a session may be started with (`--allowedTools`). A rule
Beacon sends must match an entry exactly, or the start is refused and claude never runs; with none
listed, only starts without tool rules are accepted. Keep shell rules narrow (`Bash(npm test *)`):
a bare `Bash` lets a session run any command without asking.

`reviews = true` lets Beacon run code reviews on this machine: OMP reads a snapshot of a pull request in
a private directory, with your OMP login and nothing but read, grep and glob inside that directory.
Beacon chooses the model, so each review uses your plan or credit at that model's provider. OMP gets
the environment variables of that provider only (`ANTHROPIC_...` for `anthropic/...`); if you defined a
provider of your own whose key is in a variable, name the variable in `review_env`. How a review is
kept inside: [`docs/agent.md`](../docs/agent.md#code-reviews).

`beacon-agent check` reads the file and prints what the agent would do (the token itself is never
printed).

## Run

`beacon-agent run` connects and serves until stopped (SIGINT or SIGTERM); `--verbose` logs more
(never the token). Run it under your service manager as your own user, so sessions start with your
environment and your Claude Code login. A systemd user unit, for example:

```ini
# ~/.config/systemd/user/beacon-agent.service
[Unit]
Description=Beacon machine agent

[Service]
ExecStart=/home/<user>/.local/bin/beacon-agent run
Restart=on-failure

[Install]
WantedBy=default.target
```

When another agent of the same machine takes the connection over, this one logs it and tries again
after 1 to 2 minutes, doubling up to 30: run one agent per machine. A refusal (unknown or revoked credential, agent switched off) is retried every 5 minutes; `beacon-agent
reconnect` makes a waiting agent try at once, and `beacon-agent status` shows what it is doing.

Headless runs are started in their own process group and write to files, so they keep going when the
agent restarts; the next agent reports the ones that ended meanwhile. Code reviews end with the
agent and are reported as failed.

## Files

All in `~/.beacon/agent/` (`BEACON_AGENT_HOME` moves it). Every file the agent writes there, and
every directory it creates, is readable by you only (see below):

| File | What |
|---|---|
| `config.toml` | the settings above |
| `token` | the agent's credential, written by `beacon-agent set-token` |
| `actions.jsonl` | every action received (before it runs), every refusal and result; rotated at 10 MB |
| `results.json` | the results of the last 1,000 action ids, so a repeated id is answered, not rerun |
| `state.json` | the sessions this agent started |
| `status.json` | what `beacon-agent status` prints |
| `reviews/<run id>/` | a code review while it runs: the snapshot and OMP's output; deleted when it ends |
| `reviews/<run id>.json` | marks a review Beacon has no result of yet; the next start reports it as lost |
| `runs/<session id>.jsonl` | a headless run's output (stream-json); `.err` its stderr |

How "you only" is enforced:

- **Linux and macOS:** files are created with mode 0600, directories with 0700.
- **Windows:** a file mode means nothing there and a new file takes its folder's ACL, which outside
  your profile may let every user in. So each file and directory is created with an ACL of its own
  that inherits nothing from its folder and grants full control to you (the account the agent runs
  as) and to SYSTEM (the OS itself, as for everything in your profile: backup and antivirus run as
  SYSTEM, and it can read any file anyway). Administrators are not granted access: one who must look
  has to take ownership first.

The permissions are set when a file is created, never narrowed afterwards, so there is no moment
when someone else can open it. A file or directory that already exists keeps its permissions:
`config.toml` (yours) and the folder you created it in included. `token` is replaced, not rewritten, so
it is always created that way.

## Develop

```bash
cd agent
uv sync --python 3.11
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

The guard of the code reviews is an OMP extension with tests of its own, run with
[Bun](https://bun.sh/): `bun test tests/review_guard.test.ts`. `tests/test_review_omp.py` runs the
real `omp` (on `PATH`, or named in `BEACON_TEST_OMP`) with a fake model and an empty home, and is
skipped without one; run it after an OMP update.

The tests use a fake Beacon (servers on loopback) and a fake `claude` and `omp`
(`tests/fake_claude.py`, `tests/fake_omp.py`), otherwise never the real ones; the tmux tests run a private tmux server per test.
`protocol/examples/` and `protocol/invalid/` are the shared protocol fixtures: Beacon's suite loads
them too. CI runs this suite on Linux, macOS and Windows.
