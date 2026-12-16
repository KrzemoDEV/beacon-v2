#!/usr/bin/env bash
# Prepares Phoenix's database before every start of the compose profile `tracing`; run by the
# one-shot service `phoenix-db-init` as Beacon's database superuser (PGHOST, PGUSER, PGPASSWORD
# and PGDATABASE, Beacon's database, come from compose). docs/observability.md says why.
#
#   1. beacon-db.sql, in Beacon's database: checks the tracing secrets, makes the role `phoenix`,
#      shuts it (and every other role that is not a superuser) out of Beacon's database, and
#      creates Phoenix's own database, `phoenix`.
#   2. An install from before Phoenix had its own database keeps Phoenix's data in the schema
#      `phoenix` of Beacon's database: it is copied into Phoenix's database and then dropped from
#      Beacon's. Projects, users and API keys come along, so the keys in .env keep working.
#   3. phoenix-db.sql, in Phoenix's database: the schema `phoenix` and everything in it belong to
#      the role, and only the role connects.
#
# Every step can run again: a run that stopped halfway is finished by the next one, and a run
# with everything in place changes nothing.
set -euo pipefail
cd "$(dirname "$0")"

# The database name init.sh, beacon-db.sql and compose's PHOENIX_SQL_DATABASE_URL agree on.
PHOENIX_DB=phoenix
# Errors only: DROP ... CASCADE would list every table it drops.
export PGOPTIONS='-c client_min_messages=warning'

run_psql() {  # run_psql <database> [psql arguments...]
  local database=$1
  shift
  psql --no-psqlrc --quiet --set=ON_ERROR_STOP=1 --dbname="$database" "$@"
}
query() {  # query <database> <sql>: the single value it returns
  run_psql "$1" --tuples-only --no-align --command="$2"
}

run_psql "$PGDATABASE" --file=beacon-db.sql

if [ "$(query "$PGDATABASE" "SELECT count(*) FROM pg_namespace WHERE nspname = 'phoenix'")" != 0 ]; then
  # Copied already, by a run that stopped before the drop below: only the drop is left.
  copied=$(query "$PHOENIX_DB" \
    "SELECT count(*) FROM pg_class WHERE relnamespace = to_regnamespace('phoenix')")
  if [ "$copied" = 0 ]; then
    echo "phoenix-db-init: moving Phoenix's data from the database $PGDATABASE to $PHOENIX_DB"
    # The dump holds prompt text: readable by this user alone, and removed whatever happens.
    umask 077
    dump=$(mktemp)
    trap 'rm -f "$dump"' EXIT
    pg_dump --no-privileges --schema=phoenix --file="$dump" "$PGDATABASE"
    # An empty schema from an earlier run would stop the dump's CREATE SCHEMA.
    run_psql "$PHOENIX_DB" --command='DROP SCHEMA IF EXISTS phoenix CASCADE'
    # One transaction: the copy is whole, or not there at all and the next run tries again. The
    # dump's setval() calls print their results: those go nowhere; errors still show.
    run_psql "$PHOENIX_DB" --single-transaction --output=/dev/null --file="$dump"
    rm -f "$dump"
  fi
  run_psql "$PGDATABASE" --command='DROP SCHEMA phoenix CASCADE'
fi

run_psql "$PHOENIX_DB" --file=phoenix-db.sql
