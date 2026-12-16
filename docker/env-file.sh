# Reading and writing the .env file; sourced by docker/phoenix-keys.sh and docker/upgrade-env.sh,
# which set `env_file` first and remove `env_tmp` (when set) in their EXIT trap.

# One KEY=value line from the env file, read literally: a password may contain $ or !, so the
# file is never sourced. Surrounding quotes are dropped; a missing key gives an empty string.
# A carriage return (a file saved with Windows line ends) is dropped too, as compose does:
# otherwise `KEY=` followed by one would count as set here and as empty in compose.
get_env() {
  { grep -E "^$1=" "$env_file" || true; } | tail -n 1 | cut -d= -f2- | tr -d '\r' |
    sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

# Whether the env file has a line for KEY at all (an empty value counts).
has_env() {
  grep -qE "^$1=" "$env_file"
}

# Set KEY=value in the env file, replacing an existing line or appending one. The value goes
# through the environment, not the command line, so it never shows up in `ps`. The new content
# goes into a sibling file (first a copy of the original, so it keeps the original's
# permissions) that is then renamed over it: an interrupted run or a full disk never leaves a
# half-written .env, which holds every other secret of the installation too.
set_env() {
  env_tmp="$(mktemp "$env_file.XXXXXX")"
  cp -p "$env_file" "$env_tmp"
  K="$1" V="$2" awk '
    BEGIN { k = ENVIRON["K"]; v = ENVIRON["V"]; done = 0 }
    index($0, k "=") == 1 { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$env_file" >"$env_tmp"
  mv -f "$env_tmp" "$env_file"
}
