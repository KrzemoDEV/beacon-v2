#!/usr/bin/env bash
# Fails when a tracked file holds something that belongs to one deployment, not to a public
# repository: a private-network address, a real-looking e-mail address or an obvious credential.
# Everything environment-specific is configuration (CLAUDE.md), so the tracked tree has none.
#
# Test fixtures use documentation values (example.com, 10.0.0.5, "ghp_SECRET123"); the few that
# look like the real thing are named below, by file, so a new one is a deliberate edit here and a
# lookalike anywhere else fails. Run it from anywhere: scripts/public-repo-scan.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# Lock files and the generated API schema carry maintainer e-mail addresses of third parties.
GENERATED=(':!scripts/public-repo-scan.sh' ':!*package-lock.json' ':!*uv.lock' ':!frontend/src/api/openapi.json')

failed=0
# scan <title> <extended regex> <allow regex for "path:line:match" lines, or ''>
scan() {
  local title=$1 pattern=$2 allow=$3 hits
  hits=$(git grep -nIoE "${pattern}" -- . "${GENERATED[@]}" || true)
  if [ -n "${allow}" ]; then
    hits=$(printf '%s\n' "${hits}" | grep -viE "${allow}" || true)
  fi
  if [ -n "${hits//[[:space:]]/}" ]; then
    printf '%s\n%s\n\n' "${title}:" "${hits}" >&2
    failed=1
  fi
}

OCTET='[0-9]{1,3}'
scan "private-network addresses" \
  "(^|[^0-9.])(10\.${OCTET}\.${OCTET}\.${OCTET}|192\.168\.${OCTET}\.${OCTET}|172\.(1[6-9]|2[0-9]|3[01])\.${OCTET}\.${OCTET})([^0-9]|\$)" \
  '^backend/tests/test_machines\.py:[0-9]+:.*10\.0\.0\.(1|5)([^0-9]|$)'

# An e-mail address, minus the documentation domains, the ssh user of a git remote (git@host:...)
# and what only looks like one (a decorator after a line break in a test string, a file name).
# The leading class skips the user part of a URL (https://user:token@host), which is no address.
scan "e-mail addresses" \
  '(^|[^A-Za-z0-9._%+:/-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' \
  '@([A-Za-z0-9-]+\.)*(example\.(com|org|net)|invalid|test|localhost|users\.noreply\.github\.com)$|[^A-Za-z0-9]git@|[a-z]@pytest\.fixture$|u2060@(notes|a)\.txt$'

# nosemgrep: detected-aws-access-key-id-value -- detector regex, not a credential
credentials_re='(ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
# nosemgrep: detected-aws-access-key-id-value -- fake test-fixture values, not credentials
credentials_allow='^backend/tests/[^:]*:[0-9]+:(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIAABCDEFGHIJKLMNOP|xoxb-1234567890-abc)$'
scan "credentials" "${credentials_re}" "${credentials_allow}"

if [ "${failed}" -ne 0 ]; then
  echo "A tracked file holds deployment-specific data. Use configuration (BEACON_* variables, .env)" >&2
  echo "or a documentation value; for a test fixture that must look real, name it in $0." >&2
  exit 1
fi
echo "public-repo scan: clean"
