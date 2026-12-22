#!/usr/bin/env bash
# Moves the installation in this checkout to a commit of its upstream branch, using the image the
# `image.yml` workflow published for that commit (`sha-<7 chars>`), never a build on the host.
#
#   docker/deploy.sh [REF]        # REF: a commit, tag or branch; default: the upstream (origin/main)
#
# Run it on the host, from any directory; from another machine: `ssh <host> <checkout>/docker/deploy.sh`.
# In order (docs/operations.md, "Upgrade"):
#   1. fetch, and resolve REF to a commit that is the checkout's HEAD or ahead of it (forward only:
#      going back means restoring the dump from before the migration, see the runbook);
#   2. wait until the registry has `sha-<commit>` (CI and the publish run after a merge to main);
#   3. docker/backup.sh;
#   4. fast-forward the checkout, so compose.yaml and the scripts match the image;
#   5. docker/upgrade-env.sh, then pin BEACON_IMAGE in .env to `<image>:sha-<commit>`;
#   6. docker compose pull + up -d --wait, and check that the app runs that commit.
#
# The image repository is ghcr.io/<owner>/<name> of the GitHub repository `origin` points to, as
# GitHub names it now (a renamed or transferred repository is followed).
# Environment overrides:
#   BEACON_DEPLOY_IMAGE   the image repository, without a tag
#   BEACON_DEPLOY_WAIT    seconds to wait for the image (default 3600)
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
env_file="$root/.env"
env_tmp=""

say() { printf 'deploy: %s\n' "$*"; }
die() { printf 'deploy: %s\n' "$*" >&2; exit 1; }

# ghcr.io/<owner>/<name> (lower case, as the registry wants it) of the repository behind origin.
image_repository() {
  local url slug full
  url="$(git -C "$root" remote get-url origin)"
  slug="$(printf '%s\n' "$url" | sed -nE 's#^.*github\.com[:/]([^/]+/[^/]+)$#\1#p')"
  slug="${slug%.git}"
  [ -n "$slug" ] || die "origin ($url) is not a GitHub repository: set BEACON_DEPLOY_IMAGE"
  # The API follows a rename or a transfer; the old package may still hold stale tags.
  full="$(curl -fsSL "https://api.github.com/repos/$slug" |
    sed -nE 's/^  "full_name": "([^"]+)".*/\1/p' | head -n 1)"
  [ -n "$full" ] || die "could not ask GitHub for $slug: set BEACON_DEPLOY_IMAGE"
  printf 'ghcr.io/%s\n' "$(printf '%s' "$full" | tr '[:upper:]' '[:lower:]')"
}

# Whether the registry has the tag (anonymous pull: the package is public).
image_exists() {
  local repository="${1#ghcr.io/}" tag="$2" token
  token="$(curl -fsS "https://ghcr.io/token?scope=repository:$repository:pull" |
    sed -nE 's/.*"token":"([^"]+)".*/\1/p')"
  # Quiet: a 404 is the answer "not yet".
  curl -fs -o /dev/null -I \
    -H "Authorization: Bearer $token" \
    -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json" \
    "https://ghcr.io/v2/$repository/manifests/$tag"
}

main() {
  cd "$root"
  [ -f "$env_file" ] || die "$env_file not found: this is not an installed checkout"
  # get_env, set_env.
  . "$root/docker/env-file.sh"
  trap 'rm -f ${env_tmp:+"$env_tmp"}' EXIT

  # One deploy at a time.
  exec 9>"${TMPDIR:-/tmp}/beacon-deploy.lock"
  flock -n 9 || die "another deploy is running"

  git fetch --quiet --tags origin
  local upstream='@{upstream}' target head short repository image
  local ref="${1:-$upstream}"
  target="$(git rev-parse --verify --quiet "$ref^{commit}")" || die "unknown ref: $ref"
  head="$(git rev-parse HEAD)"
  git merge-base --is-ancestor "$head" "$target" ||
    die "$ref (${target:0:7}) is not ahead of the checkout (${head:0:7}): going back is a restore (docs/operations.md)"
  short="${target:0:7}"
  repository="${BEACON_DEPLOY_IMAGE:-$(image_repository)}"
  image="$repository:sha-$short"
  say "target $short $(git log -1 --format=%s "$target")"

  local waited=0 limit="${BEACON_DEPLOY_WAIT:-3600}"
  until image_exists "$repository" "sha-$short"; do
    [ "$waited" -lt "$limit" ] || die "$image is not in the registry after ${limit}s: is CI red for $short?"
    [ "$waited" -gt 0 ] || say "waiting for $image (CI and the publish workflow)"
    sleep 30
    waited=$((waited + 30))
  done
  say "image $image is published"

  say "backing up the database"
  docker/backup.sh

  if [ "$head" != "$target" ]; then
    git merge --ff-only --quiet "$target"
    say "checkout moved ${head:0:7} -> $short"
  fi

  docker/upgrade-env.sh
  if [ "$(get_env BEACON_IMAGE)" != "$image" ]; then
    say "BEACON_IMAGE: $(get_env BEACON_IMAGE) -> $image"
    set_env BEACON_IMAGE "$image"
  fi

  docker compose pull --quiet app worker
  docker compose up -d --wait

  local revision
  revision="$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' \
    "$(docker compose ps -q app)")"
  [ "$revision" = "$target" ] || die "the app runs $revision, not $target"
  docker compose ps --format 'table {{.Service}}\t{{.Status}}'
  say "deployed $short"
}

# Parsed whole before it runs: step 4 may rewrite this file under the running shell.
main "$@"; exit $?
