#!/usr/bin/env bash
# Brings the .env of an existing installation up to date with compose.yaml, so that an upgrade
# keeps doing what the installation did before. Run it after `git pull`, before
# `docker compose up` (docs/operations.md, "Upgrade"). Running it again changes nothing.
#
#   docker/upgrade-env.sh
#
# What it adds, each only when the variable has no line in .env yet:
#   BEACON_BIND_ADDRESS=0.0.0.0
#     compose.yaml publishes Beacon's port on 127.0.0.1 unless BEACON_BIND_ADDRESS says
#     otherwise. An .env from before that published it on every interface, and machines on the
#     network may report to it there: this keeps them reporting. An .env made from the current
#     .env.example has the line (127.0.0.1) and is left alone.
#   PHOENIX_BIND_ADDRESS=0.0.0.0
#     The same for Phoenix's port, when the tracing profile is set up (PHOENIX_SECRET is set):
#     a model proxy on another machine may export traces to it.
#
# It says what it added; it never prints a secret.
# Environment override: ENV_FILE (default: .env in the repository root).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
env_file="${ENV_FILE:-$root/.env}"

[ -f "$env_file" ] || { echo "upgrade-env: $env_file not found" >&2; exit 1; }

# get_env, has_env and set_env.
. "$root/docker/env-file.sh"
env_tmp=""
trap 'rm -f ${env_tmp:+"$env_tmp"}' EXIT

changed=""
if ! has_env BEACON_BIND_ADDRESS; then
  set_env BEACON_BIND_ADDRESS 0.0.0.0
  changed=yes
  echo "BEACON_BIND_ADDRESS=0.0.0.0 added: Beacon stays reachable from other machines, over"
  echo "  plain HTTP, as before. To serve it through a TLS proxy instead, see docs/operations.md"
  echo "  (\"Reaching Beacon from other machines\") and set it to 127.0.0.1."
fi
if [ -n "$(get_env PHOENIX_SECRET)" ] && ! has_env PHOENIX_BIND_ADDRESS; then
  set_env PHOENIX_BIND_ADDRESS 0.0.0.0
  changed=yes
  echo "PHOENIX_BIND_ADDRESS=0.0.0.0 added: Phoenix stays reachable from other machines, as"
  echo "  before. If only this host sends it traces, set it to 127.0.0.1."
fi
[ -n "$changed" ] || echo "upgrade-env: $env_file is up to date"
