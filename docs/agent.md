# Machine agent: design, protocol and safety notes

`beacon-agent` is a small program that runs on a machine you have connected to Beacon. It opens one
outbound WebSocket to Beacon and, when Beacon asks, lists, starts, feeds and stops Claude Code
sessions on that machine. Beacon never opens a connection to a machine and holds no shell credential
for any host: it can only send one of six typed actions down a socket the machine opened itself,
and the agent checks each one again against its own configuration before it does anything.

Code: `agent/` (the agent: its own Python project, see [`agent/README.md`](../agent/README.md)),
`backend/src/beacon/agents/` (gateway, presence, dispatch, listener, protocol, CLI),
`backend/src/beacon/domain/agents.py` (the closed vocabulary), `api/agents.py`, migration `0016`.
The shared protocol fixtures are in `agent/protocol/`.

## Off unless switched on twice (fail closed)

| Switch | Default | Effect |
|---|---|---|
| `BEACON_AGENT_ENABLED` (server) | `false` | Off: `/api/agent/ws` refuses every agent and nothing can be dispatched, whatever a machine's own switch says. |
| A machine's agent credential | none | None issued: nothing can log in as that machine's agent (HTTP 401). See [The agent's credential](#the-agents-credential). |
| A machine's agent switch | off | Off: that machine's agent is refused (HTTP 403) and nothing is dispatched to it. A newly enrolled machine only reports. |
| The agent's `allowed_roots` | none | None configured: every `start_session` is refused on the machine itself. |
| The agent's `reviews` | `false` | Off: every `review_pull` is refused on the machine itself (`not_allowed`). |
| The agent's `allowed_tools` | none | A tool rule Beacon sends must be on this list, exactly; none listed: every start that asks for one is refused. |

The per-machine switch is `PATCH /api/machines/{machine_id}/agent` with `{"enabled": true}`, for
the logged-in panel user only (a machine token cannot call it), audited as `machine.agent_enable` /
`machine.agent_disable`. A revoked machine cannot be enabled.

In the panel it is the switch on the machine's card under **Machines**. Until an agent has connected
it reads "Allow an agent on this machine" and asks for confirmation; it is absent when agents are
off on the server, and for revoked machines. An agent that was refused waits 5 minutes before it
tries again; `beacon-agent reconnect` makes it try at once. When an agent is refused because the
machine's switch is off, the card says "An agent tried to connect, allow it" (the machine's
`agent.refused_at`, written at most once a minute and cleared when the switch changes). From a
shell, the same switch is:

```bash
curl -c jar -H 'Content-Type: application/json' -d '{"password":"<panel password>"}' \
  https://beacon.example/api/auth/login
curl -b jar https://beacon.example/api/machines          # find the machine_id
curl -b jar -X PATCH -H 'Content-Type: application/json' -d '{"enabled":true}' \
  https://beacon.example/api/machines/<machine_id>/agent
```

`GET /api/machines` shows each machine's `agent`: the switch, whether this Beacon accepts agents
at all (`available`), and presence (`not_installed`, `connected`, `offline`) with the agent's version,
platform, capabilities and number of running sessions.

Disabling a machine's agent, revoking its credential or the machine, or enrolling the machine again
closes its socket as soon as the change commits (`NOTIFY beacon_agent_dispatch`), and every action
still waiting for it ends `expired` (audited). Every heartbeat checks the machine again, in case that
notice was missed.

## The agent's credential

The agent logs in with a credential of its own (`ba_...`), not with the reporter's token (`bm_...` in
`~/.beacon/token`). Each opens only its own door: the agent's opens `/api/agent/ws` and the two
[review routes](#code-reviews), the reporter's everything a machine reports or reads (`/events`, `/mcp`,
the ledger). Beacon stores only the SHA-256 of either.

You issue it, for one machine at a time, in the Beacon container:

```bash
docker compose exec app beacon-agent-credential issue <machine>     # prints it once
docker compose exec app beacon-agent-credential revoke <machine>
```

and store it on the machine, where it is asked for and never shown:

```bash
beacon-agent set-token      # writes ~/.beacon/agent/token, readable by you only
```

The same over the API, for the logged-in panel user only: `POST` and `DELETE
/api/machines/{machine_id}/agent/credential`. `GET /api/machines` says when the current one was issued
(`agent.credential_issued_at`), never what it is. The panel has no buttons for it yet. Both are audited
(`machine.agent_credential_issue`, `machine.agent_credential_revoke`).

| What you do | The agent | The reporter |
|---|---|---|
| Issue again (rotate) | The old credential stops at once (4401). `set-token` with the new one connects a waiting agent within a second or so, without a restart. | Goes on |
| Revoke the credential | Refused until you issue another | Goes on |
| Run the reporter's install command again | Reconnects by itself: its credential and its switch move to the new machine row. An action or a code review that was running is lost. | Gets a new token, the old one is revoked |
| Revoke the machine | Refused | Refused |

There is no way to trade the reporter's token for an agent credential, on purpose: every session on the
machine can read that token. The separation lets you replace one without the other; it does not hide the
agent's credential from sessions, which run as the same user and can read that file too.

### Upgrading from an agent that used the reporter's token

Beacon refuses the reporter's token on the agent's routes as soon as it is upgraded (401), so an agent
from before stays offline until you do this on its machine:

1. Update the agent (`uv tool install --force ./agent` from a current checkout).
2. Remove the `token_file` line from `~/.beacon/agent/config.toml`. (`set-token` refuses to write over
   the reporter's token, so forgetting this breaks nothing.)
3. Issue a credential and store it, as above.
4. Restart the agent's service, this once: the running program is still the old one.

## Who can send an action

In this release: an operator with a shell in the Beacon container, the chat's session actions
once the operator approves them, and the signed-in operator starting a session from a project in the
panel.

```bash
docker compose exec app beacon-agent-dispatch <machine> list_sessions
docker compose exec app beacon-agent-dispatch <machine> start_session \
  '{"mode": "headless", "cwd": "/home/<user>/src/app", "prompt": "Run the tests"}'
```

It is audited as `human` / `cli`, prints the action's row once it is final (or after `--wait`
seconds, 30 by default) and exits 0 when the action succeeded, 1 when it did not, 2 when Beacon
refused to send it. `GET /api/machines/{machine_id}/agent/actions` lists a machine's latest actions.

In the panel, **Recent agent actions** on the machine's card under **Machines** shows the latest 20:
what was asked, for which session, by whom, when, and how it ended, with the agent's error if it did
not work. An open list follows the live stream. It only shows: nothing can be sent from it.

### From a project in the panel

`POST /api/projects/{slug}/sessions` (a signed-in person only) starts a new session of the project
on a machine:

```json
{"machine": "mac-mini", "tool": "omp", "prompt": "Fix the failing build", "model": "gpt-5"}
```

`machine` is the machine's name; `tool` is `claude` (the default) or `omp`; `prompt` and `model` are
optional. There is no way to name a folder: `cwd` is the folder of the project's most recent session
on that machine that reported one, so the machine has to have run the project once. The answer is
202 with the queued action (the row `GET /api/machines/{machine_id}/agent/actions` lists), audited as
`agent.dispatch` by the person who asked; the session shows up on the board once it runs. The tool
decides the mode:

- `claude` opens in a terminal (tmux) where the agent can, else it runs the prompt headless, which
  needs one (422 without).
- `omp` always opens in a terminal and needs an agent that reports the `omp` capability (409
  otherwise: OMP is not installed, `omp_path` is not set, or there is no tmux). OMP keeps its own
  approval modes, so Beacon sets no `permission_mode` or `allowed_tools` for it.

Unknown project or machine is 404; agents off, no agent connected for the machine, or no known
folder is 409, with a message that says which.

### From the chat

The chat's `start_session`, `send_to_session` and `stop_session` proposals go through the chat's
policy like every other action, but all three (like `answer_permission`) can never be `auto`: they
are on the hard floor in `domain/actions.py`, so each waits for a click. Once approved, the handler in
`ai/handlers.py` queues one action for the machine's agent through the same dispatch the command
uses, audited as the approving person, with the proposal's id:

| Chat action | Agent action | Parameters Beacon fills in |
|---|---|---|
| `send_to_session` | `send_input` | the session id and text; the machine is the session's own |
| `stop_session` | `stop_session` | the session id; `grace_s` 10 |
| `start_session` | `start_session` | `cwd`: the folder of the project's most recent session on that machine that reported one (never a path the model chose); `mode`: `interactive` when the agent can (tmux), else `headless`, which needs a prompt |

So `start_session` needs a project, and a session of that project must have run on that machine
once. The proposal stays `approved` (the card says "approved, running") until the agent answers:
then it becomes `executed` with the agent's result, or `failed` with its refusal or error, or
`failed` when the action expired undelivered or without an answer. Either way a notice goes to the
conversation; the agent's words in it are fenced as data. The stranded-proposal sweep leaves a
proposal alone while its action is open. With `BEACON_AGENT_ENABLED` off, or no agent connected
for the machine, the proposal fails with "no machine agent connected" and nothing is queued.

## The actions

| Kind | Parameters | What the agent does |
|---|---|---|
| `list_sessions` | none | Lists the 100 most recent sessions it started, running or ended. |
| `start_session` | `mode` (`headless` or `interactive`), `cwd` (absolute), `prompt` (required for headless), `permission_mode` (`default`, `acceptEdits` or `plan`), `allowed_tools` (up to 50 permission rules), `model`, `name`, `tool` (`claude`, the default, or `omp`) | Headless: `claude -p --session-id <new uuid> --output-format stream-json --verbose --permission-mode <mode> [--permission-prompts none] [--model] [--allowedTools ...]`, the prompt on stdin, output to a file, in its own process group. Interactive (macOS, Linux; tmux 3 or newer): the same claude without `-p` in a detached `tmux` session `beacon-<first 8 of the id>`, then the prompt is pasted in. `tool: omp` is interactive only (`headless` is `unsupported`): `omp --session-id <new uuid> [--model]` in the same kind of tmux session; omp keeps its own approval modes, so a `permission_mode` other than `default` or any `allowed_tools` is `invalid_params`. It needs `omp_path` in the config and shows as the `omp` capability (the omp version) only when that omp's `--help` lists `--session-id` and tmux 3+ is available; otherwise `omp_missing`. The session id is omp's own, so [Beacon's omp reporter](omp.md) links it to the board. |
| `send_input` | `session_id`, `text`, `submit` (default true) | Headless: resumes the finished session with `text` as its next turn (`busy` while a run is going). Interactive: pastes `text` with bracketed paste and presses Enter if `submit`; refused with `busy` while Claude Code shows a dialog (its Enter would answer it), and with `not_found` once the session has ended or when the tmux session is not the one the agent started. Typing into a session can do anything typing at that terminal can do. |
| `stop_session` | `session_id`, `grace_s` (0-30, default 10) | Headless: SIGINT to the run's group, SIGTERM after `grace_s`, SIGKILL 5 s later (Windows: Ctrl-Break, then terminate). Interactive: Escape, `/exit` and Enter, then `kill-session` after `grace_s`. |
| `kill_session` | `session_id`, `started_before` (the session's last event), `tmux_target` (a pane id, `%12`) and/or `pid`, `grace_s` (0-30, default 10) | For a session a human started, when Beacon archives it (a session the agent started is stopped as `stop_session` would). Pane (macOS, Linux; the user's default tmux server): a claude or omp must run in it; Escape, `/exit` and Enter, then `kill-pane` if it is still there after `grace_s`. Otherwise the process: it must run claude or omp in a folder under `allowed_roots` (on Windows, where the folder cannot be read, it must be the configured `claude_path`/`omp_path` itself); SIGTERM to that process only, SIGKILL after `grace_s`. The process (or the agent in the pane) must have started before `started_before` (60 s of clock skew allowed), so a reused pid or pane is left alone. Anything else is `not_allowed`; a pane or process that is gone is `already_exited`. The reporter sends the pane and the pid with every event. |

| `review_pull` | `run_id` (a UUID), `model` (OMP's id with its provider, `provider/model`), `max_minutes` (1-60, default 30) | Runs a code review with OMP over a snapshot of a pull request: see [Code reviews](#code-reviews). The result only says the review was started; its findings go to Beacon over HTTP. |

**Watching a session.** The browser has no terminal into a machine: Beacon holds no shell
credential for any host and the agent runs only the closed set of actions above, so nothing relays
a terminal. A session Beacon started in tmux (`tmux_session` on `GET /api/sessions/{id}`, the
agent's `beacon-<first 8 of the id>`, kept only in that shape because it ends up in a pasted
command) shows two commands in the session page's Workspace card, to run on that machine:
`tmux attach -r -t <name>` to watch read-only and `tmux attach -t <name>` to join and type. They
leave out `-L`: an agent configured with `tmux_socket` needs it added by hand. A headless run, a
session a person started and one that has ended show none.

Prompts and typed text are at most 10,000 characters and may not hold control characters other
than tab, newline and carriage return. A tool rule or model may not start with `-`. Beacon refuses
such parameters at dispatch (422) and the agent refuses them again. `bypassPermissions` (or any
mode other than the three above) is refused on both sides.

The session id is chosen by the agent and passed to claude, so the hook events the reporter sends
carry it: `GET /api/sessions` marks a session `started_by_beacon` when a `start_session` on the
same machine chose its id.

A session started for a task (the Assign dialog's "New session", `docs/board.md`) carries a
`session_id` (a UUID) chosen by Beacon instead. Only an agent whose `hello` reports the
`preset_session_id` capability is sent one (older agents refuse unknown parameters; Beacon answers
409 "update beacon-agent"). The agent refuses an id it already runs (`invalid_params`), and starts
that session with `BEACON_TASK_SESSION=<the id>` in its environment (`tmux new-session -e`, or the
headless run's environment, resumes included). The reporter (Claude Code and OMP) turns
`directives` on for a session whose id equals that variable, so the task's brief reaches it even
where `BEACON_DIRECTIVES` / `BEACON_OMP_DIRECTIVES` are off. The variable is bound to the id, so a
repository's `.env` cannot switch directives on for any other session.

An interactive start with a prompt does not type the prompt into a dialog Claude Code shows at start
(trusting the folder, say): the result then says `prompt_sent: false` and the dialog is left to the
user.

Only a person (the operator) may dispatch catch-all tool rules: a bare `Bash` or `PowerShell`, a
specifier made only of wildcards (`Bash(*)`), or a wildcard in the tool name. Anything acting for a
person (the chat, a policy) is refused with 422. The agent's own `allowed_tools` applies to everyone.

## Code reviews

`review_pull` runs a fresh headless OMP over the files of a pull request. Beacon names a run, a model
and a time limit, and nothing else: no path, prompt, flag or address. When Beacon sends one, and what
becomes of the findings, is in [`github.md`](github.md#reviews-by-an-agent).

It is off until the machine's owner sets `reviews = true` in the agent's `config.toml`. The agent then
reports the `review_pull` capability if the OMP at `omp_path` has every option a review needs (it does
not need tmux; it is not offered on Windows). At most `max_reviews` run at once (default 2), counted
apart from the sessions; over it the action is refused with `limit_reached`. The code goes to the
provider of the model Beacon names, with the machine's own OMP login.

1. The agent answers that the review was started. From here every outcome is the run's result.
2. It fetches `GET <beacon_url>/api/agent/reviews/<run_id>/bundle` with its credential: a gzipped
   tar (layout below). A download that breaks off is tried again.
3. It unpacks that into `reviews/<run_id>/` in the agent directory and runs OMP there.
4. It sends `POST <beacon_url>/api/agent/reviews/<run_id>/result`, tries again for about a minute while
   Beacon cannot be reached, and deletes the directory whatever happened.

| In the bundle | What |
|---|---|
| `prompt.md` | What the reviewer is asked to do. |
| `schema.json` | The JSON schema of the answer. |
| `src/` | The repository at the pull request's head, and nothing of Beacon's. |
| `review/` | Beacon's files about the pull request, without subdirectories: `diff.patch` (required), `PR.md`, ... |

The reviewer finds `review/` and the prompt as `.review/` in the repository, in place of whatever the
repository has under that name, so a pull request cannot pass its own files for Beacon's. These files
are rewritten as clean UTF-8 (bad bytes replaced, control characters but tab and line feed dropped), so
that one odd byte in a pull request cannot make its diff unreadable. A review in which the diff was
never read successfully is reported as failed.

```json
{"findings": [{"title": "", "severity": "high", "file": "src/a.py", "line": 12, "failure": ""}],
 "error": null, "seconds": 412, "cost_usd": 0.84,
 "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
 "tool_calls": 57, "blocked_calls": 0}
```

Exactly one of `findings` and `error` is null. `error` is one sentence (out of time, no valid answer,
the diff not read, the model's usage limit, a bad bundle, OMP failed, the agent stopped, a result that
cannot be sent) without a path of the machine;
the details are in the agent's log. `cost_usd` and `tokens` are null when no model answered.

**The code is untrusted.** It can hold text that tells the reviewer what to do, and files that make a
coding agent run programs. The worst it may cause is a wrong review:

- The address is always the configured `beacon_url`, and a redirect is refused. The bundle is at most
  100 MiB, unpacks to at most 1 GiB, 100,000 files and directories and 50 levels, in at most 5
  minutes, and holds only plain files and directories: a link, a device or a path outside its
  directory refuses the whole bundle, so whoever builds it has to leave links out. So do two paths
  that are one on the machine's file system (`Auth.py` and `auth.py` on a Mac) and a name it cannot
  hold; the error names the path.
- OMP reads a lot from the directory it works in: `.env`, MCP servers, extensions, settings, context
  files, rules, even its system prompt. Some of that runs commands, and some attaches any file it
  names with `@`. So OMP is started from an empty directory and given the snapshot with `--cwd`; all
  its discovery providers are switched off, whichever directory they look in, yours included; its
  system prompt is the agent's ([`review_system.md`](../agent/src/beacon_agent/review_system.md)); and
  it may load no MCP server. The agent also takes the top-level `.omp` and `.git` out of the snapshot.
  What the pull request changes there is still in its diff.
- OMP attaches files that a prompt mentions with `@`, so it is told one fixed sentence: to read
  `.review/prompt.md`. What is read through a tool is not expanded.
- The model has `read`, `grep` and `glob`. A guard extension
  ([`review_guard.ts`](../agent/src/beacon_agent/review_guard.ts)) checks each call: only paths inside
  the snapshot after following symlinks, and no `~`, `..`, `#`, `%`, query, URL, internal address or
  archive member. `read` opens only UTF-8 text, and no file whose name makes OMP hand it to a media
  tool, a converter or a database. A call the guard does not understand, or that OMP could understand
  in two ways, is refused; a few oddly named files of a repository are therefore out of reach. It also
  takes MCP tools out of every request, and lets OpenRouter use only hosts that do not keep or train
  on the code. OMP ends when the guard does not load.
- OMP does not get the agent's environment, only what a program needs (`PATH`, `HOME`, locale, proxy
  and certificate settings), where OMP keeps your login, and the variables of the provider Beacon
  named (`OPENROUTER_...` for `openrouter/...`). `review_env` in the config adds names, for a provider
  of your own. OMP still reads its own `.env` files in your home directory.
- The agent's own settings for OMP ([`review_settings.yml`](../agent/src/beacon_agent/review_settings.yml))
  win over yours: no advisor, no memory, no fallback to another model. `--offline` keeps OMP's helper
  requests with the review's provider. A model that searches the web (`:online`, or an OpenRouter
  variant that is not known) is refused on both sides.

This rests on how OMP behaves (19.8.6 when it was written), so
[`tests/test_review_omp.py`](../agent/tests/test_review_omp.py) runs the real OMP with a fake model over
a repository that tries all of it. CI has no OMP: run these tests after updating it.

**Ending.** OMP is told the time limit and gets 15 seconds more; then its whole process group is
killed. A review is never adopted: an agent that is stopped kills its reviews and reports them as
failed. After a crash, the next start kills what still runs (its command line must name the run),
deletes the files and reports the run as lost; until then OMP's own time limit holds.

## What the agent checks on its own

Whatever Beacon sends, on the machine:

- `cwd` is first checked as text: network and device paths (`\\server\share`, `\\?\`) are
  refused, control characters too, and the path with `..` collapsed must sit under an allowed root.
  Only then is it resolved (symlinks followed) and checked again: it must be an existing directory
  under one of the resolved `allowed_roots`.
- Every tool rule must be on the machine's `allowed_tools` list, exactly, or the start (or a later
  resume) is refused with `invalid_params` and claude is never run.
- At most `max_concurrent` sessions run (default 2); a start or resume is counted under a lock. Code
  reviews have a limit of their own (`max_reviews`).
- `claude_path` and `omp_path` are absolute paths to executables (on Windows only a native `.exe`:
  `.cmd` and `.bat` shims are refused because `cmd.exe` re-parses their arguments).
- Only sessions it started can be fed or stopped (`not_managed` otherwise). `kill_session` ends a
  session a human started only after its own checks (a claude or omp, under `allowed_roots`;
  `not_allowed` otherwise). Agents from before it lack the `kill_session` capability, and Beacon
  then archives without ending the session.
- Every process is started from an argument list; nothing goes through a shell. The prompt is on
  stdin, never in the command line.
- An action past its expiry (with 30 s of clock-skew tolerance) is refused.
- Every action is written to `actions.jsonl` (0600) before it runs, refusals included. An action
  id seen again gets its stored result, and one that was running when the agent died is reported as
  failed: nothing runs twice.
- `beacon_url` must be `https://`, except for a loopback address or with `allow_insecure_http =
  true` (the connection carries the agent's credential and the commands that start sessions).

## Protocol (version 1)

JSON text frames, at most 64 KiB (`uvicorn --ws-max-size 65536` in the image), each an envelope:

```json
{"v": 1, "type": "heartbeat", "id": "<unique>", "ts": "2026-11-28T12:00:00Z", "data": {}}
```

| Direction | Type | Data |
|---|---|---|
| agent → Beacon | `hello` | version, protocols, platform, capabilities, `max_concurrent`, the sessions it runs |
| Beacon → agent | `welcome` | the chosen protocol, the machine's name, `heartbeat_s` (30) |
| agent → Beacon | `heartbeat` | number of running sessions |
| Beacon → agent | `action` | `action_id` (uuid), `kind`, `expires_at`, `params` |
| agent → Beacon | `action_ack` | `action_id`, `accepted` |
| agent → Beacon | `action_result` | `action_id`, `ok`, `result` or `error` (`code`, `message`) |
| agent → Beacon | `session_exited` | `session_id`, `exit_code`, and for headless runs `result_text`, `cost_usd`, `is_error` |

Error codes: `unsupported`, `invalid_params`, `not_found`, `not_managed`, `not_allowed`, `busy`, `cwd_not_allowed`,
`limit_reached`, `expired`, `claude_missing`, `omp_missing`, `tmux_missing`, `spawn_failed`, `internal`.

`agent/protocol/examples/` holds one valid frame of each kind and `agent/protocol/invalid/` frames
that must be refused (a skipping permission mode, a relative cwd, a flag as a tool rule, control
characters in text, a prompt sent along with a review, NUL, unknown types and fields, ...). Both test suites load the same files, so the
two implementations cannot drift apart: Beacon validates with Pydantic, the agent by hand (it has no
dependency but `websockets`).

**Connecting.** The agent sends [its credential](#the-agents-credential) as
`Authorization: Bearer`. Beacon refuses before the upgrade: 401 for an unknown or revoked one, 403
when agents are off or the machine is not enabled. A valid `hello` must arrive within 10 s. One
socket per machine: a newer one closes the older (4409, and that agent stops for good).

**Close codes.** 4400 protocol error, 4401 machine or credential revoked, or credential replaced, 4403
disabled, 4409 superseded, 4426 no common protocol version, 4429 more than 600 messages a minute, 1001
Beacon shutting down, the machine enrolled again, or the agent not reading what it is sent (a write that
takes over 10 s). After 401/403/4401/4403 the agent waits 5
minutes before it tries again; after 4409 (another agent of the same machine took over) it logs that
and waits 1 to 2 minutes, doubling up to 30, before trying again; otherwise it reconnects after a random wait that grows to at
most 60 s.
`beacon-agent reconnect` makes a waiting agent try at once.

## An action's life

`dispatch()` checks the server switch, the machine (live, enabled, its agent connected) and the
agent's capabilities, validates the parameters, writes an `agent_actions` row (`queued`), an
`agent.dispatch` audit row and a `NOTIFY` in one transaction. The app process holding the machine's
socket marks the row `sent`, commits, and only then writes the frame: no transaction waits on a
socket. The agent's ack makes it `accepted`; its result makes it `succeeded`, `failed`, or `rejected`
(refused before running). A session's exit is merged into the result of the action that started or
last resumed it. Every ack, result and exit is applied only to rows of the socket's own machine.

| State | Meaning |
|---|---|
| `queued` | Stored, not on the wire yet. |
| `sent` | Handed to the machine's socket. |
| `accepted` | The agent acked it and is running it. |
| `succeeded` / `failed` | The agent ran it and said how it went. |
| `rejected` | The agent refused it before running it. |
| `expired` | Not delivered before `expires_at`, or no result 10 minutes after it; never run later. Final: an answer that arrives later is only recorded in the audit log (`agent.late_result`). |

Write actions expire after `BEACON_AGENT_ACTION_TTL_SECONDS` (60), `list_sessions` after
`BEACON_AGENT_LIST_TTL_SECONDS` (15); the worker's `agent_action_expiry` job runs every 15 s. On
every agent connect, and whenever the app's dispatch listener reconnects, open actions are sent
again; the agent answers a repeat from its record. A dispatch locks the machine's row, so a disable
or revoke at the same moment expires the new action too, and an action is never sent to a machine that
is disabled or revoked by then. Audit actions: `agent.connect`, `agent.superseded`,
`agent.dispatch`, `agent.result`, `agent.late_result`, `agent.session_exited` (once per run),
`agent.expired`, plus the switch's `machine.agent_enable` / `machine.agent_disable`. Panels get an `agent` message on the live stream for presence and action
changes.

## Session text is data

`result_text` and anything else a session produced that comes back in a result is stored as data:
the panel must show it as text, and a model must only ever read it fenced (`UNTRUSTED_RESULTS` in
`ai/executor.py`). The agent strips control characters from it before sending.

## Known limits

- No panel control yet for sending arbitrary actions by hand.
- The chat starts a session only in a folder a session of the project already reported from that
  machine.
- No installer or service files: the agent is installed and run as a service by hand
  ([`agent/README.md`](../agent/README.md)).
- Code reviews are not offered on Windows, where the agent cannot end everything OMP started.
- Interactive sessions need tmux and are not offered on Windows. Stopping a headless run on
  Windows ends its main process, not processes it started.
- Sessions run with the agent's own environment (Claude Code needs the user's).
- `agent_actions` rows are kept; there is no retention job for them yet.
- The panel shows no agent credential and has no buttons to issue or revoke one (command and API only).
- When the agent restarts, it takes over a headless run an earlier agent started only if the
  process with the recorded id still names that session on its command line (`ps`). On Windows
  there is no such check: a live process with the recorded id is taken to be the run.
- At start, the app marks every agent connection recorded in the database as closed. This assumes
  a single app process holds the agent sockets, which is how the image runs.
- A dialog is recognised by Claude Code's numbered `1. Yes` choice at the bottom of the pane; the
  agent also refuses to type when it cannot read the pane.
