"""A fake GitHub REST API, for the GitHub App client's tests (and the review's).

Never a real GitHub in tests. It answers the handful of routes Beacon uses,
the way GitHub does (checked against GitHub's REST documentation):

* ``POST /app/installations/{id}/access_tokens``: the App's JWT (RS256, signed
  with the test's throwaway key) in exchange for an installation token;
* ``GET /installation/repositories?per_page=&page=``: every repository of the
  fake but the ``hidden`` ones (the App is not installed there);
* ``GET /repos/{owner}/{repo}/pulls?head=owner:branch&state=&per_page=&page=``:
  newest first; like the list of repositories, with an ``ETag``, and a 304 for
  a request that names it (``If-None-Match``);
* ``GET|POST /repos/{owner}/{repo}/pulls[/{number}]``;
* ``GET /repos/{owner}/{repo}/pulls/{number}/files?per_page=&page=``;
* ``GET /repos/{owner}/{repo}/commits/{sha}/check-runs|status``,
  ``GET /repos/{owner}/{repo}/rules/branches/{branch}`` and
  ``.../branches/{branch}``, with ETags; ``denied`` answers them 403;
* ``POST /repos/{owner}/{repo}/pulls/{number}/reviews``;
* ``GET /repos/{owner}/{repo}/git/ref/heads/{branch}``;
* ``GET /repos/{owner}/{repo}/tarball/{sha}``: a 302 to a signed URL on the
  fake download host (``CODELOAD_HOST``), which serves the archive without
  any ``Authorization`` (the signature in the URL is the credential).

Every repository route wants ``Authorization: Bearer <installation token>``
of a token it issued and that has not expired, else 401. ``down`` makes
every route answer 503; ``scripted`` queues raw answers (a redirect, a 500)
for the next repository or download requests (token exchanges are never
scripted).

In tests it runs in-process through ``httpx2.ASGITransport``:
``GitHubClient(settings, transport=fake.transport())``. The transport takes
requests for any host, so ``Recorded.host`` tells where the client went.
"""

import asyncio
import hashlib
import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from beacon.config import Settings

APP_ID = "4242"
INSTALLATION_ID = 77
HTML_HOST = "https://github.com"
# github.com's download host, where a tarball request is redirected.
CODELOAD_HOST = "codeload.github.com"
# The signature GitHub puts in a download URL; the fake download host wants it.
DOWNLOAD_TOKEN = "signed-download-token"
# The commit at the tip of a branch the test gave no head of its own.
DEFAULT_HEAD = "f" * 40
# When a pull request merged through the API was merged, by GitHub's clock.
MERGED_AT = "2026-02-03T04:05:06Z"


def make_key_pair() -> tuple[bytes, bytes]:
    """A throwaway RSA key pair (private PEM, public PEM), made per test and
    never written anywhere but the test's own temporary directory."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private, public


def github_settings(base: Settings, key_file: Path) -> Settings:
    """``base`` with the GitHub App switched on against the fake's ids."""
    return base.model_copy(
        update={
            "github_enabled": True,
            "github_app_id": APP_ID,
            "github_private_key_file": key_file,
            "github_installation_id": INSTALLATION_ID,
        }
    )


@dataclass
class FakePull:
    number: int
    head: str
    base: str
    title: str
    body: str
    head_sha: str
    state: str = "open"  # GitHub's: "open" or "closed"
    merged: bool = False
    author: str | None = "octocat"
    draft: bool = False
    created_at: str = "2026-01-01T00:00:00Z"
    updated_at: str = "2026-01-01T00:00:00Z"
    merged_at: str = "2026-01-01T00:00:00Z"
    # "owner/name" of the fork the head branch is in; None: the repository itself.
    fork: str | None = None


@dataclass
class FakeFile:
    filename: str
    status: str = "modified"
    additions: int = 1
    deletions: int = 0
    patch: str | None = "@@ -1 +1 @@\n-old\n+new"
    previous_filename: str | None = None


@dataclass
class FakeRepo:
    # GitHub's, which a rename does not change.
    id: int = 0
    default_branch: str = "main"
    branches: set[str] = field(default_factory=set)
    pulls: list[FakePull] = field(default_factory=list)
    files: dict[int, list[FakeFile]] = field(default_factory=dict)
    # pull number -> its commit messages, oldest first.
    commits: dict[int, list[str]] = field(default_factory=dict)
    # "base...head" -> (commit (sha, message) pairs oldest first, files); an
    # unknown span is a 404.
    compares: dict[str, tuple[list[tuple[str, str]], list[FakeFile]]] = field(default_factory=dict)
    reviews: list[dict[str, Any]] = field(default_factory=list)
    # commit sha -> the gzip'd tar served for it.
    tarballs: dict[str, bytes] = field(default_factory=dict)
    # branch -> the commit at its tip; a branch not named here is at DEFAULT_HEAD.
    heads: dict[str, str] = field(default_factory=dict)
    # commit sha -> its check runs and its commit statuses, as GitHub's JSON.
    check_runs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    statuses: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # commit sha -> its Actions runs, as GitHub's JSON.
    workflow_runs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # branch -> the contexts its rulesets, and its classic protection, require.
    ruleset_checks: dict[str, list[str]] = field(default_factory=dict)
    protected_checks: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Recorded:
    method: str
    host: str
    path: str
    query: dict[str, str]
    body: Any
    authorization: str | None
    # What GitHub answered with (None: the answer was down or scripted).
    status: int | None = None


@dataclass
class FakeGitHub:
    public_key: bytes
    # "owner/name" -> its state.
    repos: dict[str, FakeRepo] = field(default_factory=dict)
    # What happens on GitHub just before it answers with a pull request's files.
    before_files: deque[Callable[[], None]] = field(default_factory=deque)
    _ids: int = 0
    # How long an installation token lives.
    token_lifetime: timedelta = timedelta(hours=1)
    # token -> expiry.
    tokens: dict[str, datetime] = field(default_factory=dict)
    # The claims of every App JWT that was accepted.
    jwt_claims: list[dict[str, Any]] = field(default_factory=list)
    requests: list[Recorded] = field(default_factory=list)
    down: bool = False
    # Repositories the App is not installed on: "owner/name".
    hidden: set[str] = field(default_factory=set)
    # Permissions the installation has not accepted: "check-runs", "status",
    # "rules" or "branches" answer 403.
    denied: set[str] = field(default_factory=set)
    # The same names, answered 502 instead.
    unanswered: set[str] = field(default_factory=set)
    # What the next merge is answered with instead: (status, JSON body).
    merge_refusal: tuple[int, Any] | None = None
    # Raw answers for the next repository requests, in order: (status, JSON
    # body, headers). Token exchanges go through, so a test need not count them.
    scripted: deque[tuple[int, Any, dict[str, str]]] = field(default_factory=deque)
    # Only requests whose path holds this take a scripted answer.
    scripted_path: str = ""
    # How long the download host waits before it answers.
    download_delay_seconds: float = 0.0

    def __post_init__(self) -> None:
        self.app = Starlette(
            routes=[
                Route(
                    "/app/installations/{installation:int}/access_tokens",
                    self._access_token,
                    methods=["POST"],
                ),
                Route("/installation/repositories", self._repositories, methods=["GET"]),
                Route("/repos/{owner}/{repo}/pulls", self._pulls, methods=["GET", "POST"]),
                Route("/repos/{owner}/{repo}/pulls/{number:int}", self._pull, methods=["GET"]),
                Route(
                    "/repos/{owner}/{repo}/pulls/{number:int}/files", self._files, methods=["GET"]
                ),
                Route(
                    "/repos/{owner}/{repo}/pulls/{number:int}/commits",
                    self._commits,
                    methods=["GET"],
                ),
                Route(
                    "/repos/{owner}/{repo}/commits/{sha}/check-runs",
                    self._check_runs,
                    methods=["GET"],
                ),
                Route("/repos/{owner}/{repo}/actions/runs", self._workflow_runs, methods=["GET"]),
                Route(
                    "/repos/{owner}/{repo}/commits/{sha}/status",
                    self._statuses,
                    methods=["GET"],
                ),
                Route(
                    "/repos/{owner}/{repo}/rules/branches/{branch:path}",
                    self._rules,
                    methods=["GET"],
                ),
                Route(
                    "/repos/{owner}/{repo}/branches/{branch:path}",
                    self._protection,
                    methods=["GET"],
                ),
                Route("/repos/{owner}/{repo}/compare/{span:path}", self._compare, methods=["GET"]),
                Route(
                    "/repos/{owner}/{repo}/pulls/{number:int}/reviews",
                    self._review,
                    methods=["POST"],
                ),
                Route(
                    "/repos/{owner}/{repo}/pulls/{number:int}/merge",
                    self._merge,
                    methods=["PUT"],
                ),
                Route(
                    "/repos/{owner}/{repo}/git/ref/heads/{branch:path}",
                    self._branch,
                    methods=["GET"],
                ),
                Route(
                    "/repos/{owner}/{repo}/tarball/{sha}",
                    self._tarball,
                    methods=["GET"],
                ),
                Route("/{owner}/{repo}/legacy.tar.gz/{sha}", self._download, methods=["GET"]),
            ]
        )

    def transport(self) -> httpx2.ASGITransport:
        return httpx2.ASGITransport(app=self.app)

    # --- test setup -----------------------------------------------------------------

    def repo(self, slug: str) -> FakeRepo:
        if slug not in self.repos:
            self._ids += 1
            self.repos[slug] = FakeRepo(id=self._ids)
        return self.repos[slug]

    def rename(self, old: str, new: str) -> None:
        self.repos[new] = self.repos.pop(old)

    def add_pull(
        self, slug: str, *, head: str, base: str = "main", title: str = "work", **kw: Any
    ) -> FakePull:
        repo = self.repo(slug)
        repo.branches.add(head)
        number = 1 + max((p.number for p in self._all_pulls()), default=0)
        pull = FakePull(
            number=number,
            head=head,
            base=base,
            title=title,
            body=kw.pop("body", ""),
            head_sha=kw.pop("head_sha", f"{number:040x}"),
            **kw,
        )
        repo.pulls.append(pull)
        return pull

    def _all_pulls(self) -> list[FakePull]:
        return [p for repo in self.repos.values() for p in repo.pulls]

    def api_requests(self) -> list[Recorded]:
        """Every request to the API except the token exchanges."""
        return [
            r for r in self.requests if not r.path.startswith("/app/") and r.host != CODELOAD_HOST
        ]

    def download_requests(self) -> list[Recorded]:
        return [r for r in self.requests if r.host == CODELOAD_HOST]

    def token_requests(self) -> list[Recorded]:
        return [r for r in self.requests if r.path.startswith("/app/")]

    # --- HTTP -----------------------------------------------------------------------

    async def _record(self, request: Request) -> Response | None:
        """Record the request; an answer when the fake is down or scripted."""
        raw = await request.body()
        self.requests.append(
            Recorded(
                method=request.method,
                host=request.url.hostname or "",
                path=request.url.path,
                query=dict(request.query_params),
                body=await request.json() if raw else None,
                authorization=request.headers.get("authorization"),
            )
        )
        if self.down:
            return JSONResponse({"message": "Service Unavailable"}, status_code=503)
        path = request.url.path
        if self.scripted and not path.startswith("/app/") and self.scripted_path in path:
            status, body, headers = self.scripted.popleft()
            return JSONResponse(body, status_code=status, headers=headers)
        return None

    def _authorised(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        expiry = self.tokens.get(token)
        return scheme == "Bearer" and expiry is not None and expiry > datetime.now(UTC)

    async def _access_token(self, request: Request) -> Response:
        if (answer := await self._record(request)) is not None:
            return answer
        if request.path_params["installation"] != INSTALLATION_ID:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            claims = jwt.decode(
                token,
                self.public_key,
                algorithms=["RS256"],
                issuer=APP_ID,
                options={"require": ["iat", "exp", "iss"]},
            )
        except jwt.PyJWTError:
            return JSONResponse({"message": "A JSON web token could not be decoded"}, 401)
        if scheme != "Bearer":
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        self.jwt_claims.append(claims)
        issued = f"ghs_fake{len(self.tokens) + 1:04d}"
        expires_at = datetime.now(UTC) + self.token_lifetime
        self.tokens[issued] = expires_at
        return JSONResponse(
            {"token": issued, "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
            status_code=201,
        )

    def _repo_or_none(self, request: Request) -> FakeRepo | None:
        # Like GitHub, whatever the case of the name.
        slug = f"{request.path_params['owner']}/{request.path_params['repo']}".lower()
        return next((repo for name, repo in self.repos.items() if name.lower() == slug), None)

    async def _guard(self, request: Request) -> tuple[Response | None, FakeRepo | None]:
        if (answer := await self._record(request)) is not None:
            return answer, None
        if not self._authorised(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401), None
        repo = self._repo_or_none(request)
        slug = f"{request.path_params['owner']}/{request.path_params['repo']}"
        if repo is None or slug in self.hidden:
            return JSONResponse({"message": "Not Found"}, status_code=404), None
        return None, repo

    async def _repositories(self, request: Request) -> Response:
        if (answer := await self._record(request)) is not None:
            return answer
        if not self._authorised(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        names = sorted(set(self.repos) - self.hidden)
        chunk = [self.listed(name) for name in _page(names, request)]
        return self._tagged(request, {"total_count": len(names), "repositories": chunk})

    def listed(self, slug: str) -> dict[str, Any]:
        """The repository as the installation's list has it."""
        repo = self.repos[slug]
        return {"id": repo.id, "full_name": slug, "default_branch": repo.default_branch}

    def _tagged(self, request: Request, body: Any) -> Response:
        """``body`` with its ETag, or a 304 when the request names that one."""
        etag = f'W/"{hashlib.sha256(json.dumps(body).encode()).hexdigest()}"'
        same = request.headers.get("if-none-match") == etag
        self.requests[-1].status = 304 if same else 200
        if same:
            return Response(status_code=304, headers={"etag": etag})
        return JSONResponse(body, headers={"etag": etag})

    def _pull_json(self, request: Request, pull: FakePull) -> dict[str, Any]:
        owner, name = request.path_params["owner"], request.path_params["repo"]
        state = "closed" if pull.merged else pull.state
        here = next(r for n, r in self.repos.items() if n.lower() == f"{owner}/{name}".lower())
        repo = {"id": here.id, "full_name": f"{owner}/{name}"}
        return {
            "number": pull.number,
            "html_url": f"{HTML_HOST}/{owner}/{name}/pull/{pull.number}",
            "state": state,
            "title": pull.title,
            "body": pull.body,
            "user": None if pull.author is None else {"login": pull.author},
            "draft": pull.draft,
            "created_at": pull.created_at,
            "updated_at": pull.updated_at,
            "closed_at": None if state == "open" else pull.merged_at,
            "merged_at": pull.merged_at if pull.merged else None,
            "head": {
                "ref": pull.head,
                "sha": pull.head_sha,
                "repo": {"id": 10_000 + here.id, "full_name": pull.fork} if pull.fork else repo,
            },
            "base": {"ref": pull.base, "sha": "0" * 40, "repo": repo},
        }

    async def _pulls(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        if request.method == "POST":
            return await self._open(request, repo)
        owner = request.path_params["owner"]
        head = request.query_params.get("head")
        state = request.query_params.get("state", "open")
        pulls = sorted(repo.pulls, key=lambda p: p.number, reverse=True)
        if head is not None:
            pulls = [p for p in pulls if f"{(p.fork or owner).split('/')[0]}:{p.head}" == head]
        if state != "all":
            pulls = [p for p in pulls if ("closed" if p.merged else p.state) == state]
        return self._tagged(request, [self._pull_json(request, p) for p in _page(pulls, request)])

    async def _open(self, request: Request, repo: FakeRepo) -> Response:
        body = self.requests[-1].body or {}
        head, base = body.get("head"), body.get("base")
        if head not in repo.branches:
            return JSONResponse({"message": "Validation Failed"}, status_code=422)
        if any(p.head == head and p.state == "open" and not p.merged for p in repo.pulls):
            return JSONResponse(
                {"message": "Validation Failed: A pull request already exists"}, status_code=422
            )
        slug = f"{request.path_params['owner']}/{request.path_params['repo']}"
        pull = self.add_pull(
            slug, head=str(head), base=str(base), title=body["title"], body=body.get("body", "")
        )
        return JSONResponse(self._pull_json(request, pull), status_code=201)

    def _find(self, repo: FakeRepo, number: int) -> FakePull | None:
        return next((p for p in repo.pulls if p.number == number), None)

    async def _pull(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        pull = self._find(repo, request.path_params["number"])
        if pull is None:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        return JSONResponse(self._pull_json(request, pull))

    async def _files(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        if self.before_files:
            self.before_files.popleft()()
        files = repo.files.get(request.path_params["number"], [])
        return JSONResponse([_file_json(f) for f in _page(files, request)])

    async def _permitted(
        self, request: Request, what: str
    ) -> tuple[Response | None, FakeRepo | None]:
        answer, repo = await self._guard(request)
        if repo is not None and what in self.denied:
            message = "Resource not accessible by integration"
            return JSONResponse({"message": message}, status_code=403), None
        if repo is not None and what in self.unanswered:
            return JSONResponse({"message": "Bad Gateway"}, status_code=502), None
        return answer, repo

    async def _check_runs(self, request: Request) -> Response:
        answer, repo = await self._permitted(request, "check-runs")
        if repo is None:
            return answer or Response(status_code=500)
        runs = repo.check_runs.get(request.path_params["sha"], [])
        return self._tagged(request, {"total_count": len(runs), "check_runs": _page(runs, request)})

    async def _workflow_runs(self, request: Request) -> Response:
        answer, repo = await self._permitted(request, "actions")
        if repo is None:
            return answer or Response(status_code=500)
        runs = repo.workflow_runs.get(request.query_params["head_sha"], [])
        return self._tagged(request, {"workflow_runs": _page(runs, request)})

    async def _statuses(self, request: Request) -> Response:
        answer, repo = await self._permitted(request, "status")
        if repo is None:
            return answer or Response(status_code=500)
        statuses = repo.statuses.get(request.path_params["sha"], [])
        return self._tagged(request, {"statuses": _page(statuses, request)})

    async def _rules(self, request: Request) -> Response:
        answer, repo = await self._permitted(request, "rules")
        if repo is None:
            return answer or Response(status_code=500)
        contexts = repo.ruleset_checks.get(request.path_params["branch"], [])
        checks = [{"context": c} for c in contexts]
        rules = [{"type": "deletion"}]
        if checks:
            parameters = {"required_status_checks": checks}
            rules.append({"type": "required_status_checks", "parameters": parameters})
        return self._tagged(request, _page(rules, request))

    async def _protection(self, request: Request) -> Response:
        answer, repo = await self._permitted(request, "branches")
        if repo is None:
            return answer or Response(status_code=500)
        contexts = repo.protected_checks.get(request.path_params["branch"], [])
        required = {
            "enforcement_level": "non_admins" if contexts else "off",
            "contexts": contexts,
            "checks": [{"context": c, "app_id": None} for c in contexts],
        }
        return self._tagged(request, {"protection": {"required_status_checks": required}})

    async def _commits(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        messages = repo.commits.get(request.path_params["number"], [])
        per_page = min(int(request.query_params.get("per_page", "30")), 100)
        page = int(request.query_params.get("page", "1"))
        start = (page - 1) * per_page
        chunk = messages[start : page * per_page]
        return JSONResponse(
            [
                {"sha": f"{start + i + 1:040x}", "commit": {"message": m}}
                for i, m in enumerate(chunk)
            ]
        )

    async def _compare(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        found = repo.compares.get(request.path_params["span"])
        if found is None:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        commits, files = found
        return JSONResponse(
            {
                "merge_base_commit": {"sha": "0" * 40, "commit": {"message": "base"}},
                "commits": [{"sha": s, "commit": {"message": m}} for s, m in commits],
                "files": [_file_json(f) for f in files],
            }
        )

    async def _review(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        number = request.path_params["number"]
        if self._find(repo, number) is None:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        body = self.requests[-1].body or {}
        repo.reviews.append({"number": number, **body})
        review_id = 1000 + len(repo.reviews)
        owner, name = request.path_params["owner"], request.path_params["repo"]
        url = f"{HTML_HOST}/{owner}/{name}/pull/{number}#pullrequestreview-{review_id}"
        return JSONResponse({"id": review_id, "html_url": url, "state": "COMMENTED"})

    async def _merge(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        pull = self._find(repo, request.path_params["number"])
        if pull is None:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        if self.merge_refusal is not None:
            status, refused = self.merge_refusal
            return JSONResponse(refused, status_code=status)
        if pull.merged or pull.state != "open":
            return JSONResponse({"message": "Pull Request is not mergeable"}, status_code=405)
        body = self.requests[-1].body or {}
        if body.get("sha") not in (None, pull.head_sha):
            return JSONResponse(
                {"message": "Head branch was modified. Review and try the merge again."},
                status_code=409,
            )
        pull.merged, pull.merged_at, pull.updated_at = True, MERGED_AT, MERGED_AT
        return JSONResponse({"sha": "f" * 40, "merged": True, "message": "Merged"})

    async def _branch(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        branch = request.path_params["branch"]
        if branch not in repo.branches:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        return JSONResponse(
            {
                "ref": f"refs/heads/{branch}",
                "object": {"sha": repo.heads.get(branch, DEFAULT_HEAD), "type": "commit"},
            }
        )

    async def _tarball(self, request: Request) -> Response:
        answer, repo = await self._guard(request)
        if repo is None:
            return answer or Response(status_code=500)
        owner, name, sha = (request.path_params[k] for k in ("owner", "repo", "sha"))
        if sha not in repo.tarballs:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        location = f"https://{CODELOAD_HOST}/{owner}/{name}/legacy.tar.gz/{sha}"
        return Response(status_code=302, headers={"location": f"{location}?token={DOWNLOAD_TOKEN}"})

    async def _download(self, request: Request) -> Response:
        if (answer := await self._record(request)) is not None:
            return answer
        if (
            request.url.hostname != CODELOAD_HOST
            or request.query_params.get("token") != DOWNLOAD_TOKEN
        ):
            return Response(status_code=404)
        await asyncio.sleep(self.download_delay_seconds)
        repo = self._repo_or_none(request)
        archive = repo.tarballs.get(request.path_params["sha"]) if repo else None
        if archive is None:
            return Response(status_code=404)
        return Response(archive, media_type="application/x-gzip")


def _page[T](items: list[T], request: Request) -> list[T]:
    per_page = min(int(request.query_params.get("per_page", "30")), 100)
    page = int(request.query_params.get("page", "1"))
    return items[(page - 1) * per_page : page * per_page]


def _file_json(f: FakeFile) -> dict[str, Any]:
    return {
        "filename": f.filename,
        "status": f.status,
        "additions": f.additions,
        "deletions": f.deletions,
        "changes": f.additions + f.deletions,
        **({"patch": f.patch} if f.patch is not None else {}),
        **({"previous_filename": f.previous_filename} if f.previous_filename is not None else {}),
    }
