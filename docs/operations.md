# Running Beacon: upgrades, backups and checks

For an installation that runs on its own host with Docker Compose (see the README for the first
start). Everything here is run in the directory that holds `compose.yaml`.

## Upgrade

The image on the host is whatever `BEACON_IMAGE` names (a published image, or the one
`docker compose build` makes). To move to a newer one:

```bash
docker/backup.sh                      # always first: a migration cannot be undone by a rollback
docker/upgrade-env.sh                 # adds to .env what keeps this install working as before
docker compose pull                   # skip if you build the image yourself
docker compose up -d --wait
```

With a published image, `docker/deploy.sh [REF]` runs these steps for one commit of `main`
(default: the newest), and it works the same over SSH from another machine
(`ssh <host> /path/to/checkout/docker/deploy.sh`):

1. It waits until the registry has `sha-<commit>`. CI and the publish workflow take a while after
   a merge. It gives up after `BEACON_DEPLOY_WAIT` seconds (default 3600).
2. It backs up the database (`docker/backup.sh`); a failed backup stops it.
3. It fast-forwards the checkout to the commit, runs `docker/upgrade-env.sh`, and sets
   `BEACON_IMAGE` in `.env` to `ghcr.io/<owner>/<name>:sha-<commit>`. The owner and name are
   those GitHub gives `origin` now, so a transferred repository is followed; override them with
   `BEACON_DEPLOY_IMAGE`.
4. It pulls the image, runs `docker compose up -d --wait`, and fails unless the app container's
   image was built from that commit.

It only moves forward. To go back, restore the dump from before the upgrade and start the older
image.

Only the app runs migrations, when it starts; the worker waits until the app is healthy and
refuses to run on a schema that is not at the head the image expects. A migration can delete or
reshape data (migration 0022, for one, deleted the sessions that belonged to no project), and the dump from
before it is the way back: restore it and start the older image.

`docker/upgrade-env.sh` changes nothing when `.env` is up to date, and says what it added
otherwise. It never changes a line that is there.

**Upgrading to loopback-published ports** (`BEACON_BIND_ADDRESS`, `PHOENIX_BIND_ADDRESS`):
compose now publishes Beacon's port, and Phoenix's, on `127.0.0.1` unless told otherwise. An
`.env` from before has neither variable, so `docker/upgrade-env.sh` sets them to `0.0.0.0` (Phoenix's
only when the tracing profile is set up): machines and a model proxy on the network keep
reaching them as before. To close the plain-HTTP port, put a TLS proxy in front (next section),
point the machines at it, then set `BEACON_BIND_ADDRESS=127.0.0.1`.

**Upgrading to Phoenix's own database:** the first `docker compose --profile tracing up -d`
after the upgrade moves Phoenix's data (traces, projects, users and API keys) out of the
`phoenix` schema of Beacon's database into a database of its own, `phoenix`, and Phoenix restarts
there; the keys in `.env` keep working. `docker compose logs phoenix-db-init` says when it moved
something. From then on `docker/backup.sh` no longer includes Phoenix's data
([`observability.md`](observability.md)).

**Upgrading past migration 0028** (two ledger visibilities instead of three, and no machine
audiences):

- Every stored `lan-only` ledger entry becomes `shared`: from then on every agent, Beacon's chat
  and its embedding model, the next checkpoint and the KB export can read it. The app's log says
  how many rows it rewrote. If some of them must never reach a hosted model, retract them in the
  panel before you upgrade (a retracted entry stays out of every agent's reads). Retracting a
  decision does not touch its ADR page: delete that page in the KB as well. Marking it superseded
  drops it from agents' KB pointers and from `kb_search` (which returns accepted, shared pages
  only); the KB search service itself keeps the page until it re-indexes.
- `private` entries are for the panel only: lan machines and a chat set to `lan` no longer read
  them, and their chunks already embedded for the chat are deleted.
- `BEACON_AI_LEDGER_AUDIENCE` and the machines' audience are gone; a leftover variable is ignored.
- A client that sends `visibility: lan-only` gets a 422. A wrapper that called
  `beacon-log digest --audience lan` drops the flag and passes `--budget 5000` for a small model
  (re-run the install command to get the new `beacon-log`).

Check what is running:

```bash
curl -fsS http://localhost:8000/api/health     # status, version, and when the worker was last seen
docker compose ps                              # db, app and worker should be healthy
```

## Reaching Beacon from other machines

Beacon speaks plain HTTP, and machines send their tokens and the panel its password over it. So
compose publishes the port on this host only, and other machines reach Beacon through a reverse
proxy that terminates TLS. With [Caddy](https://caddyserver.com) on the same host, for example
(it gets a certificate for the name and passes server-sent events through as they come):

```
beacon.example {
    reverse_proxy 127.0.0.1:8000
}
```

Then, in `.env`:

```
# The address machines and the panel use:
BEACON_PUBLIC_URL=https://beacon.example
# The login cookie travels over HTTPS only:
BEACON_COOKIE_SECURE=true
```

and `docker compose up -d`. Enroll machines (or re-run their install command) with the `https://`
address. Login throttling counts failures per client address: for it to see the real one, set
`FORWARDED_ALLOW_IPS` to the address the proxy's connections arrive from, which for a proxy on the
Docker host is the gateway of the compose network
(`docker network inspect <project>_default --format '{{(index .IPAM.Config 0).Gateway}}'`).

`BEACON_COOKIE_SECURE` is off by default because a browser drops a `Secure` cookie on plain HTTP,
and an install on a LAN without TLS could then never log in. Off, the cookie is still `Secure`
whenever the request reached Beacon over HTTPS as uvicorn sees it (only through a proxy listed in
`FORWARDED_ALLOW_IPS`).

Only if every machine is on a network you trust can you publish the port itself instead:
`BEACON_BIND_ADDRESS=0.0.0.0`.

## Backup

`docker/backup.sh [DIR]` writes a `pg_dump` of the whole database (custom format, so
`pg_restore` can restore all of it or one table) to `DIR`, `$BEACON_BACKUP_DIR` or `./backups`:

| File | What it is |
|---|---|
| `beacon-<UTC time>.dump` | the dump |
| `beacon-<UTC time>.dump.sha256` | its checksum |
| `beacon-<UTC time>.dump.counts` | rows in the core tables just before and just after the dump |

Only the newest `BEACON_BACKUP_KEEP` (default 14) dumps stay. Files are readable by their owner
only: a dump holds every session, prompt and ledger entry Beacon has stored, so treat it like the
database. It does not hold `.env` (the secrets that start the stack), so keep that somewhere safe
too. A dump on the same disk does not survive the loss of the host: copy `DIR` to another machine
(`rsync`, a backup tool) as well.

To run it every night, a systemd timer (adjust the paths and user):

```ini
# /etc/systemd/system/beacon-backup.service
[Unit]
Description=Beacon database backup

[Service]
Type=oneshot
WorkingDirectory=/opt/beacon
Environment=BEACON_BACKUP_DIR=/srv/beacon-backups
ExecStart=/opt/beacon/docker/backup.sh

# /etc/systemd/system/beacon-backup.timer
[Unit]
Description=Nightly Beacon backup

[Timer]
OnCalendar=*-*-* 02:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

`systemctl enable --now beacon-backup.timer`, then `systemctl list-timers beacon-backup` shows the
next run. A failed run leaves the unit in the `failed` state (`systemctl status beacon-backup`).

## Prove a backup restores

A backup nobody has restored is a hope. `docker/restore-test.sh [DUMP]` restores the newest dump
(or the one you name) into a throwaway Postgres container and checks that

1. `pg_restore` finishes without an error;
2. the schema is at the head the running app image expects;
3. each core table has a row count between the two readings in the `.counts` file.

It never touches the live database, removes its container afterwards and exits non-zero on any
failure. Run it after the first backup and then on a schedule (weekly, from a second timer like the
one above); a restore that fails is found while the live database is still fine.

## Restore for real

This replaces the database with the dump's contents. Stop the writers first:

```bash
docker compose stop app worker
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --if-exists "$POSTGRES_DB" \
  && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --exit-on-error' < DIR/beacon-<time>.dump
docker compose up -d --wait
```

The dump does not carry roles. With the optional tracing profile, `docker compose --profile tracing
up -d` runs `phoenix-db-init` again, which recreates Phoenix's role. If the dump is older than the
image, the app migrates it forward when it starts.

## Archived sessions

The worker's `session_archive_sweep` runs hourly and archives every session that has not reported
for `BEACON_SESSION_ARCHIVE_AFTER_DAYS` (default 7, the minimum: the lease sweep has always taken a
quiet session's task back by then). It stops sessions Beacon started; a session a person started is
never killed by the sweep (`kill=skipped`), only by a person's Archive. Each archive is in the
audit log as `session.archive` by `system`, with what happened on the machine (`kill=sent`,
`skipped`, `agent_offline`, `unsupported`, ...). An agent offline at that moment never hears of
it: the session may still run there. A newer event from an archived session that is not its end
unarchives it.

A session Beacon started that is still running on its machine after its archive (the agent was
offline, say) keeps one of the machine's `max_concurrent` slots, and a new start there fails with
`limit_reached`. **Close…** in the board's archived list (`POST /api/sessions/{id}/close`, signed-in
person only) sends the agent a `stop_session` with a 3 s grace: it ends the session and removes its
tmux session, or kills the process, which frees the slot. Only an archived session Beacon started
can be closed (409 otherwise); the audit log has `session.close` with the same `kill=` outcome.
A task whose new session was refused for that reason says so on its page: how many sessions run and
what the machine allows.

## Logs

Each service keeps its last 30 MB of log (three files of 10 MB), so a long-running host does not
fill its disk. `docker compose logs --since 1h app worker` reads them. The setting applies when a
container is created: after pulling a compose file that first has it, `docker compose up -d`
recreates the services.

## Automated checks against a running instance

`scripts/acceptance.sh` is the checklist's automated part:

```bash
BEACON_URL=https://beacon.example.com scripts/acceptance.sh
BEACON_URL=https://beacon.example.com BEACON_PASSWORD=<panel password> scripts/acceptance.sh
```

Without a password it checks health (the version, and that the worker was seen in the last two
minutes), that `/api/sessions`, `/events` and `/mcp` refuse a caller without a credential, that
an unknown API path is a real 404 and that `/install.sh` is a script. With the password it also
checks that the three actions which start or type into a session cannot be set to `auto`, and that
the install command names the address you used. It changes nothing, and exits non-zero if
anything failed. `docker/smoke-test.sh` runs it on every change.

## Cut a release

A release is a version tag; `.github/workflows/image.yml` does the rest. Check the running image first,
with `scripts/acceptance.sh` (above) and the manual items of the checklist: a real model endpoint, a real
knowledge base and real agent sessions.

1. Set the same `X.Y.Z` in `backend/pyproject.toml` (and its entry in `backend/uv.lock`) and in
   `frontend/package.json` and `package-lock.json`, and merge it to `main`. `/api/health` reports the
   backend's version.
2. Tag the merged commit and push the tag:

   ```bash
   git tag -a vX.Y.Z -m "Beacon X.Y.Z" && git push origin vX.Y.Z
   ```

3. The workflow refuses a tag that is not `v<version>` of both manifests, publishes the amd64 and arm64
   image as `ghcr.io/<owner>/beacon-v2:vX.Y.Z`, then creates the GitHub release with generated notes.
   A tag with a suffix (`v2.1.0-rc.1`) is marked a pre-release.

To run a release on a host, pin it: `BEACON_IMAGE=ghcr.io/<owner>/beacon-v2:vX.Y.Z` in `.env`, then
the upgrade steps above (back up first).
