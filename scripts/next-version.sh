#!/usr/bin/env bash
# Prints the version (X.Y.Z) that the commit checked out in the current directory is released as.
# release.yml runs it for every push to main; run it on develop to see what a release would be now.
#
#   - a feature since the last release tag: the next minor. That is a commit subject `feat: ...` (or
#     `feat(scope): ...`), or a merged pull request from a branch `feat/...`;
#   - anything else: the next patch;
#   - the version in backend/pyproject.toml when it is higher: that is how a major is released.
#
# A commit that carries a release tag already keeps its version, so a release can be run again.
set -euo pipefail

released() {  # released <git tag option> HEAD: the highest release among those tags
  git tag "$@" | sed -nE 's/^v([0-9]+\.[0-9]+\.[0-9]+)$/\1/p' | sort -V | tail -n 1
}

current=$(released --points-at HEAD)
if [ -n "${current}" ]; then
  echo "${current}"
  exit 0
fi

last=$(released --merged HEAD)
IFS=. read -r major minor patch <<<"${last:-0.0.0}"
subjects=$(git log --format=%s "${last:+v${last}..}HEAD")
if grep -qE '^feat(\([^)]*\))?!?:|^Merge pull request #[0-9]+ from [^/]+/feat/' <<<"${subjects}"; then
  next="${major}.$((minor + 1)).0"
else
  next="${major}.${minor}.$((patch + 1))"
fi

declared=$(sed -nE 's/^version = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' backend/pyproject.toml)
printf '%s\n' "${next}" "${declared}" | sort -V | tail -n 1
