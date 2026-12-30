# Branches and releases

Work is merged into `develop`. Merging `develop` into `main` releases it.

```mermaid
flowchart LR
  feat["feat/*"] --> develop
  fix["fix/*"] --> develop
  change["change/*"] --> develop
  develop -->|"release pull request"| main
  main --> release["release vX.Y.Z and its image"]
```

## Branches

| Branch | Comes from | Goes to | What it is |
|---|---|---|---|
| `main` | | | What is released. Every push to it is a release. |
| `develop` | | `main` | The next release, and the repository's default branch. |
| `feat/<name>` | `develop` | `develop` | Something new a user can see or do. |
| `fix/<name>` | `develop` | `develop` | A bug fix, an urgent one too. |
| `change/<name>` | `develop` | `develop` | Everything else: refactoring, docs, CI, dependencies. |

Tools name their own branches: `beacon/<task>` (a Beacon task) and `dependabot/...`. They go to
`develop` as well: it is the default branch, which a Beacon task starts from when none is named.

## Rules

1. `develop` and `main` change only through a pull request. Neither is deleted or force-pushed.
2. A pull request into `develop` runs every test, the security scans and SonarQube
   ([`ci.yml`](../.github/workflows/ci.yml)), and is merged only when `gate / quality-gate` is green.
   The machine agent's and the omp extension's tests run when a pull request touches them. They are
   not part of that check, so look at them before you merge. No image is built: after a change to
   the `Dockerfile`, `compose.yaml` or `docker/`, run `docker/smoke-test.sh` yourself.
3. A commit subject starts with its type: `feat:`, `fix:`, `docs:`, `ci:`, `refactor:`, `test:` or
   `chore:`. The type decides the next version (below).
4. Only `develop` goes into `main` (the check `only develop`,
   [`main-policy.yml`](../.github/workflows/main-policy.yml)). That pull request runs no tests: it
   shows the results its commit already has from the merge into `develop`, and waits while they are
   still running.
5. Merge `develop` into `main` with a **merge commit**, never squash or rebase. Those give `main`
   commits `develop` does not have, and the next release pull request conflicts with them.
6. There is no way around `develop` for an urgent fix: it is a `fix/` branch, then a release.

## Release

Open a pull request from `develop` to `main` and merge it:

```bash
gh pr create --base main --head develop --title "Release" --body ""
```

[`release.yml`](../.github/workflows/release.yml) then

1. builds the image and checks it ([`docker/smoke-test.sh`](../docker/smoke-test.sh)); a failure
   stops the release;
2. works out the version;
3. builds the amd64 and arm64 image and pushes it to `ghcr.io/<owner>/beacon-v2` as `vX.Y.Z`,
   `latest` and `sha-<short commit>`;
4. creates the tag and the GitHub release `vX.Y.Z`, whose notes list the merged pull requests.

If it fails halfway, run it again: the same commit gets the same version. If the image itself is
broken, nothing was published: merge a `fix/` branch into `develop` and release again.

Nothing is installed anywhere: a host is upgraded by hand ([`operations.md`](operations.md#upgrade)).

## Version

[`scripts/next-version.sh`](../scripts/next-version.sh) counts from the last release tag. Run it on an
up-to-date `develop` to see what a release would be now.

| Since the last release | Next version |
|---|---|
| a `feat:` commit, or a merged `feat/` branch | minor: 2.1.3 → 2.2.0 |
| anything else | patch: 2.1.3 → 2.1.4 |
| a higher version in `backend/pyproject.toml` | that version |

A major version is a decision, so nothing raises it on its own: set it on a branch with
`uv version --directory backend 3.0.0` and merge that into `develop`. Otherwise leave the version in the
repository alone. The release writes its own into the image, and `/api/health` reports it.
