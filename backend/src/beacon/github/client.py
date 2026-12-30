"""Beacon's one connection to GitHub, as a GitHub App (docs/github.md).

Every GitHub call goes through this module, so the credentials, the timeouts
and the failure mapping are decided once.

**How an App authenticates.** The App signs a short JSON Web Token (RS256,
with the private key GitHub issued for it) and trades it for an
*installation token* (``POST /app/installations/{id}/access_tokens``). That
token, valid one hour, is what the API calls carry. It is cached here and
replaced five minutes before it runs out.

**Fail closed.** ``BEACON_GITHUB_ENABLED`` off: every call raises
``GitHubUnavailable`` and nothing is ever sent anywhere.

**Outbound rules.** Requests go to ``BEACON_GITHUB_API_URL`` only, every
path is built from validated parts (``repo_slug``, ``valid_branch``,
integers), redirects are refused rather than followed, and every exchange has
one deadline and a size cap. The one exception is ``tarball``: GitHub answers
it with a redirect to a signed download URL, and exactly that one redirect is
followed, to an allowed https host only, without the token unless the target
is the API itself.

**What is polled is asked for conditionally.** The installation's
repositories and each one's open pull requests are read every couple of
minutes and rarely change. Each page is kept here with the ``ETag`` GitHub
gave it and asked for with ``If-None-Match``; GitHub does not count its 304
("not modified") against the App's hourly limit.

**Failures never carry a secret.** ``GitHubError.message`` is a sentence of
ours (plus GitHub's own short ``message`` for a 405, 409 or 422, which says
what it refused); the token, the JWT and the key never appear in it or in a log.
"""

import asyncio
import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, BinaryIO, Final, Literal
from urllib.parse import quote, urlencode

import httpx2
import jwt
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from beacon.clock import utcnow
from beacon.config import Settings
from beacon.domain.reviews import CommentSide, PrState, ReviewEvent, valid_branch
from beacon.text import one_line

log = logging.getLogger(__name__)

# One deadline for a whole exchange: the HTTP client's own timeouts apply per
# phase, so a server that drips bytes would outlast them.
REQUEST_TIMEOUT_SECONDS: Final = 20.0
# A page of 100 files with their patches is a few MB at most. Not Final:
# tests lower it.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
# GitHub lists up to 3,000 files of a pull request; Beacon reads the first
# 300, already more than anyone reviews line by line.
MAX_PR_FILES: Final = 300
FILES_PER_PAGE: Final = 100
# What the sync reads: the repositories the App's installation sees, and the
# open pull requests of each, both in pages of 100.
MAX_REPOS: Final = 1000
MAX_OPEN_PULLS: Final = 1000
LIST_PER_PAGE: Final = 100
# GitHub lists up to 250 commits of a pull request; Beacon reads them all, in
# pages of 100. A comparison answers in one page: up to 250 commits and,
# GitHub's own cap, 300 files.
MAX_PR_COMMITS: Final = 300
COMMITS_PER_PAGE: Final = 100
# Check runs or commit statuses of one commit Beacon reads.
MAX_CHECKS: Final = 300
# Lists kept for conditional requests; the oldest go first (checks are kept per
# commit, so they would otherwise pile up).
MAX_CACHED_PAGES: Final = 4000
# A repository archive, for the code around a reviewed change: one deadline
# for the redirect and the whole download, and a size cap. Not Final: tests
# lower them.
TARBALL_TIMEOUT_SECONDS = 120.0
MAX_TARBALL_BYTES = 100 * 1024 * 1024
# GitHub accepts a JWT that lives at most 10 minutes, and its clock may be a
# little behind ours: backdated a minute, valid for 9.
JWT_BACKDATE: Final = timedelta(seconds=60)
JWT_LIFETIME: Final = timedelta(minutes=9)
TOKEN_REFRESH_MARGIN: Final = timedelta(minutes=5)
API_VERSION: Final = "2022-11-28"
# How much of GitHub's explanation of a refused request is passed on.
MAX_GITHUB_MESSAGE_CHARS: Final = 300
HTTP_FOUND: Final = 302
HTTP_FORBIDDEN: Final = 403
HTTP_NOT_MODIFIED: Final = 304
HTTP_METHOD_NOT_ALLOWED: Final = 405
HTTP_CONFLICT: Final = 409
HTTP_UNPROCESSABLE: Final = 422
HTTP_TOO_MANY_REQUESTS: Final = 429

# An owner or a repository name: GitHub's characters. "." and ".." are
# refused separately: the HTTP client would resolve them as path segments.
_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
# A full commit id, as GitHub writes it.
_SHA = re.compile(r"[0-9a-f]{40}")


class GitHubError(Exception):
    """A GitHub call did not work; ``message`` is safe to show the operator."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        # GitHub's HTTP status, when it answered at all.
        self.status = status


class GitHubUnavailable(GitHubError):
    """GitHub is off, misconfigured, unreachable or busy: nothing the caller
    asked for was wrong, and the same call may work later."""


class GitHubUnanswered(GitHubUnavailable):
    """One request got no usable answer (HTTP 5xx, a timeout, no connection).
    GitHub may be down, or it may be this one request: another may work now."""


# --- what callers get and give -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Repository:
    # GitHub's id: it stays when the repository is renamed or transferred.
    github_id: int
    # A normalised remote (``github.com/owner/name``).
    name: str
    default_branch: str


@dataclass(frozen=True, slots=True)
class PullRequest:
    # GitHub's id of the repository it is in.
    repo_id: int
    number: int
    url: str
    state: PrState
    head_sha: str
    head_ref: str
    base_ref: str
    title: str
    # The author's login; None when the account is gone.
    author: str | None
    draft: bool
    # The head branch is in another repository (or in one that is gone), so
    # its name is whatever that repository's owner chose.
    from_fork: bool
    created_at: datetime
    updated_at: datetime
    # When it was closed, merged or not; None while it is open.
    closed_at: datetime | None
    # When it was merged; None unless the state is MERGED.
    merged_at: datetime | None
    # The description as its author wrote it ("" when there is none):
    # untrusted text.
    body: str = ""


@dataclass(frozen=True, slots=True)
class PrFile:
    path: str
    # The old path of a renamed file, else None.
    previous_path: str | None
    # GitHub's: added, removed, modified, renamed, copied, changed, unchanged.
    status: str
    additions: int
    deletions: int
    # The unified diff of the file; None for a binary or a too large diff.
    patch: str | None


@dataclass(frozen=True, slots=True)
class Comparison:
    """What lies between two revisions of a repository (GitHub's compare)."""

    # The commit ``head`` names.
    head_sha: str
    # The messages of the commits on ``head`` that ``base`` lacks, oldest
    # first: untrusted text.
    commits: list[str]
    # The changed files, at most ``MAX_PR_FILES``.
    files: list[PrFile]


@dataclass(frozen=True, slots=True)
class ReviewCommentIn:
    path: str
    line: int
    side: CommentSide
    body: str


@dataclass(frozen=True, slots=True)
class SubmittedReview:
    review_id: int
    url: str


@dataclass(frozen=True, slots=True)
class CheckRun:
    # GitHub's; a later run of a check has a higher one.
    run_id: int
    name: str
    # GitHub's: queued, in_progress, completed, waiting, requested, pending.
    status: str
    # GitHub's; None until completed.
    conclusion: str | None
    app_id: int | None
    # Its page on the GitHub host; None: none there.
    url: str | None
    suite_id: int | None


@dataclass(frozen=True, slots=True)
class WorkflowRun:
    # GitHub's; a later run has a higher one.
    run_id: int
    # The check suite its jobs' check runs are in.
    suite_id: int
    workflow_id: int
    event: str
    status: str
    # When its latest attempt began ("Re-run" keeps the ids and resets this).
    started_at: datetime
    branch: str | None
    # The open pull requests GitHub ties the run to: every one with that head,
    # not only the one that started it; none for a fork's.
    pulls: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CommitStatus:
    context: str
    # GitHub's: error, failure, pending, success.
    state: str
    # Its page, only when on the GitHub host.
    url: str | None


@dataclass(frozen=True, slots=True)
class RequiredCheck:
    context: str
    # The App that has to report it; None: anyone.
    app_id: int | None = None


# --- GitHub's answers, parsed at the edge ----------------------------------------------------
# Only the fields Beacon reads; GitHub sends many more, which are ignored.


class _Token(BaseModel):
    token: str = Field(min_length=1)
    expires_at: AwareDatetime


class _Repo(BaseModel):
    id: int
    full_name: str


class _InstalledRepo(_Repo):
    default_branch: str


class _Repos(BaseModel):
    repositories: list[_InstalledRepo]


class _User(BaseModel):
    login: str


class _Base(BaseModel):
    ref: str
    sha: str
    repo: _Repo


class _Head(BaseModel):
    ref: str
    sha: str
    # None: the fork the pull request came from was deleted.
    repo: _Repo | None


class _GitObject(BaseModel):
    sha: str
    type: str


class _HeadRef(BaseModel):
    ref: str
    object: _GitObject


class _Pull(BaseModel):
    number: int = Field(gt=0)
    html_url: str
    state: Literal["open", "closed"]
    title: str
    body: str | None = None
    user: _User | None = None
    draft: bool = False
    created_at: AwareDatetime
    updated_at: AwareDatetime
    closed_at: AwareDatetime | None = None
    merged_at: AwareDatetime | None = None
    head: _Head
    base: _Base


class _CommitDetail(BaseModel):
    message: str


class _Commit(BaseModel):
    sha: str
    commit: _CommitDetail


class _File(BaseModel):
    filename: str
    previous_filename: str | None = None
    status: str
    additions: int
    deletions: int
    patch: str | None = None


class _Compare(BaseModel):
    merge_base_commit: _Commit
    commits: list[_Commit]
    files: list[_File] = []


class _Review(BaseModel):
    id: int
    html_url: str


class _App(BaseModel):
    id: int


class _Suite(BaseModel):
    id: int


class _PullNumber(BaseModel):
    number: int


class _WorkflowRun(BaseModel):
    id: int
    status: str
    run_started_at: datetime
    head_branch: str | None = None
    pull_requests: list[_PullNumber] = []
    workflow_id: int
    check_suite_id: int
    event: str


class _WorkflowRuns(BaseModel):
    workflow_runs: list[_WorkflowRun]


class _CheckRun(BaseModel):
    id: int
    name: str
    status: str
    conclusion: str | None = None
    html_url: str | None = None
    app: _App | None = None
    check_suite: _Suite | None = None


class _CheckRuns(BaseModel):
    check_runs: list[_CheckRun]


class _Status(BaseModel):
    context: str
    state: str
    target_url: str | None = None


class _CombinedStatus(BaseModel):
    statuses: list[_Status]


class _RuleCheck(BaseModel):
    context: str
    integration_id: int | None = None


class _RuleParameters(BaseModel):
    required_status_checks: list[_RuleCheck] = []


class _Rule(BaseModel):
    type: str
    parameters: dict[str, Any] | None = None


class _ProtectionCheck(BaseModel):
    context: str
    app_id: int | None = None


class _ProtectedChecks(BaseModel):
    enforcement_level: str | None = None
    contexts: list[str] = []
    checks: list[_ProtectionCheck] = []


class _Protection(BaseModel):
    required_status_checks: _ProtectedChecks | None = None


class _Branch(BaseModel):
    protection: _Protection | None = None


def repo_slug(repo: str, settings: Settings) -> tuple[str, str]:
    """``("owner", "name")`` of a normalised remote (``github.com/owner/name``).

    Raises:
        GitHubError: the repository is not on the configured GitHub host, or
            its owner or name has characters GitHub would not give it.
    """
    host, _, path = repo.partition("/")
    owner, _, name = path.partition("/")
    # Normalised remotes have a lowercase host; the setting may not.
    expected_host = settings.github_host.lower()
    if host != expected_host or not _is_name(owner) or not _is_name(name):
        raise GitHubError(f"{repo!r} is not a repository on {settings.github_host}")
    return owner, name


def _is_name(value: str) -> bool:
    return _NAME.fullmatch(value) is not None and value not in {".", ".."}


def _branch(name: str) -> str:
    if not valid_branch(name):
        raise GitHubError(f"{name!r} is not a branch name Beacon accepts")
    return name


def _revision(value: str) -> str:
    """A branch name or a commit id, for a compare."""
    if _SHA.fullmatch(value) is None and not valid_branch(value):
        raise GitHubError(f"{value!r} is not a branch or a commit Beacon accepts")
    return value


def _number(number: int) -> int:
    if number < 1:
        raise GitHubError(f"{number} is not a pull request number")
    return number


@dataclass(frozen=True, slots=True)
class _Answer:
    """GitHub's answer to one request: its parsed JSON (None without a body)
    and its ``ETag``."""

    body: object
    etag: str | None = None
    # A 304: the copy the request named is still current, and there is no body.
    not_modified: bool = False


class GitHubClient:
    """One per process (``app.state.github``, or ``shared()`` in the worker).

    Building one opens nothing and reads no key: that happens on the first call.
    """

    def __init__(
        self, settings: Settings, *, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        # Tests pass a transport that reaches an in-process fake GitHub.
        self.transport = transport
        self._http: httpx2.AsyncClient | None = None
        # (installation token, when it expires)
        self._token: tuple[str, datetime] | None = None
        # One token purchase at a time: concurrent calls wait for it instead
        # of each buying their own.
        self._token_lock = asyncio.Lock()
        # Page of a polled list -> (its ETag, what it held), see _read_page.
        self._pages: dict[tuple[str, str, int], tuple[str, list[Any]]] = {}

    @property
    def configured(self) -> bool:
        return self.settings.github_enabled

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    # --- the API -----------------------------------------------------------------------

    async def installation_repos(self) -> list[Repository]:
        """The repositories the App's installation sees, at most ``MAX_REPOS``."""
        host = self.settings.github_host

        def repos(answer: object) -> list[Repository]:
            return [
                Repository(
                    github_id=r.id,
                    name=f"{host}/{r.full_name}".lower(),
                    default_branch=r.default_branch,
                )
                for r in _parse(_Repos, answer).repositories
            ]

        return await self._read_list("/installation/repositories", {}, repos, MAX_REPOS)

    async def open_pulls(self, repo: str) -> list[PullRequest]:
        """The open pull requests of ``repo``, newest first, at most
        ``MAX_OPEN_PULLS``."""
        owner, name = repo_slug(repo, self.settings)

        def pulls(answer: object) -> list[PullRequest]:
            return [self._pull(item) for item in _parse_list(_Pull, answer)]

        path = f"/repos/{owner}/{name}/pulls"
        return await self._read_list(path, {"state": "open"}, pulls, MAX_OPEN_PULLS)

    async def find_pull(self, repo: str, head_branch: str) -> PullRequest | None:
        """The newest pull request from ``head_branch`` of ``repo`` itself (not
        of a fork), in any state (open, closed or merged), or None."""
        owner, name = repo_slug(repo, self.settings)
        params = {
            "head": f"{owner}:{_branch(head_branch)}",
            "state": "all",
            "sort": "created",
            "direction": "desc",
        }
        answer = await self._api("GET", f"/repos/{owner}/{name}/pulls", params=params)
        # ``head`` names the branch's owner, who may have a fork here too.
        pulls = (self._pull(pull) for pull in _parse_list(_Pull, answer))
        return next((pull for pull in pulls if not pull.from_fork), None)

    async def get_pull(self, repo: str, number: int) -> PullRequest:
        owner, name = repo_slug(repo, self.settings)
        answer = await self._api("GET", f"/repos/{owner}/{name}/pulls/{_number(number)}")
        return self._pull(_parse(_Pull, answer))

    async def branch_exists(self, repo: str, branch: str) -> bool:
        try:
            await self._api("GET", self._head_path(repo, branch))
        except GitHubError as exc:
            if exc.status == 404:
                return False
            raise
        return True

    async def branch_head(self, repo: str, branch: str) -> str | None:
        """The commit at the tip of ``branch`` of ``repo`` (40 lowercase hex
        characters, what ``tarball`` takes); None when there is no such branch.

        Raises:
            GitHubError: GitHub refused, or its answer names no commit.
            GitHubUnavailable: GitHub is off, unreachable or too slow.
        """
        try:
            answer = await self._api("GET", self._head_path(repo, branch))
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise
        head = _parse(_HeadRef, answer).object
        if head.type != "commit" or _SHA.fullmatch(head.sha) is None:
            raise GitHubError("GitHub's answer names no commit for that branch")
        return head.sha

    def _head_path(self, repo: str, branch: str) -> str:
        owner, name = repo_slug(repo, self.settings)
        # git/ref (singular) matches the exact ref; git/refs would match prefixes.
        return f"/repos/{owner}/{name}/git/ref/heads/{quote(_branch(branch), safe='/')}"

    async def open_pull(
        self, repo: str, *, head: str, base: str, title: str, body: str
    ) -> PullRequest:
        """Open a pull request from ``head`` into ``base`` (both branches of ``repo``).

        Raises:
            GitHubError: with status 422 when GitHub refuses it (one is
                already open for ``head``, or the branch does not exist).
        """
        owner, name = repo_slug(repo, self.settings)
        payload = {"title": title, "head": _branch(head), "base": _branch(base), "body": body}
        answer = await self._api("POST", f"/repos/{owner}/{name}/pulls", body=payload)
        return self._pull(_parse(_Pull, answer))

    async def pull_files(self, repo: str, number: int) -> list[PrFile]:
        """The changed files of a pull request, at most ``MAX_PR_FILES``.

        A list of exactly ``MAX_PR_FILES`` may have been cut: the pull request
        can have more files than Beacon reads.
        """
        owner, name = repo_slug(repo, self.settings)
        path = f"/repos/{owner}/{name}/pulls/{_number(number)}/files"
        files: list[PrFile] = []
        for page in range(1, MAX_PR_FILES // FILES_PER_PAGE + 1):
            params = {"per_page": str(FILES_PER_PAGE), "page": str(page)}
            batch = _parse_list(_File, await self._api("GET", path, params=params))
            files.extend(_file(item) for item in batch)
            if len(batch) < FILES_PER_PAGE:
                return files
        log.info(
            "pull request %s of %s: only the first %s files are read", number, repo, len(files)
        )
        return files

    async def pull_commits(self, repo: str, number: int) -> list[str]:
        """The commit messages of a pull request, oldest first, at most
        ``MAX_PR_COMMITS``."""
        owner, name = repo_slug(repo, self.settings)
        path = f"/repos/{owner}/{name}/pulls/{_number(number)}/commits"
        messages: list[str] = []
        for page in range(1, MAX_PR_COMMITS // COMMITS_PER_PAGE + 1):
            params = {"per_page": str(COMMITS_PER_PAGE), "page": str(page)}
            batch = _parse_list(_Commit, await self._api("GET", path, params=params))
            messages.extend(item.commit.message for item in batch)
            if len(batch) < COMMITS_PER_PAGE:
                return messages
        log.info(
            "pull request %s of %s: only the first %s commits are read",
            number,
            repo,
            len(messages),
        )
        return messages

    async def compare(self, repo: str, base: str, head: str) -> Comparison:
        """What ``head`` (a branch or a commit id) adds to ``base``: its
        commit, the messages of the commits ``base`` lacks (oldest first) and
        the changed files, as GitHub answers in one page (at most 250 commits
        and ``MAX_PR_FILES`` files).

        Raises:
            GitHubError: a revision Beacon does not accept, or GitHub refused
                (404 when either revision is unknown).
            GitHubUnavailable: GitHub is off, unreachable or too slow.
        """
        owner, name = repo_slug(repo, self.settings)
        span = f"{quote(_revision(base), safe='/')}...{quote(_revision(head), safe='/')}"
        answer = _parse(_Compare, await self._api("GET", f"/repos/{owner}/{name}/compare/{span}"))
        # No commit ahead: head is an ancestor of base, so it is the merge base.
        head_sha = answer.commits[-1].sha if answer.commits else answer.merge_base_commit.sha
        return Comparison(
            head_sha=head_sha,
            commits=[item.commit.message for item in answer.commits],
            files=[_file(item) for item in answer.files[:MAX_PR_FILES]],
        )

    # --- checks ------------------------------------------------------------------------

    async def check_runs(self, repo: str, sha: str) -> list[CheckRun]:
        """The latest check runs of a commit, at most ``MAX_CHECKS`` (needs the
        App's "Checks: read")."""

        def runs(answer: object) -> list[CheckRun]:
            return [
                CheckRun(
                    run_id=r.id,
                    name=r.name,
                    status=r.status,
                    conclusion=r.conclusion,
                    app_id=None if r.app is None else r.app.id,
                    url=self._on_host(r.html_url),
                    suite_id=None if r.check_suite is None else r.check_suite.id,
                )
                for r in _parse(_CheckRuns, answer).check_runs
            ]

        path = f"{self._commit_path(repo, sha)}/check-runs"
        return await self._read_list(path, {"filter": "latest"}, runs, MAX_CHECKS)

    async def workflow_runs(self, repo: str, sha: str) -> list[WorkflowRun]:
        """The GitHub Actions runs of a commit, at most ``MAX_CHECKS`` (needs
        "Actions: read")."""
        owner, name = repo_slug(repo, self.settings)
        if _SHA.fullmatch(sha) is None:
            raise GitHubError("not a commit id (40 lowercase hexadecimal characters)")

        def runs(answer: object) -> list[WorkflowRun]:
            return [
                WorkflowRun(
                    run_id=r.id,
                    suite_id=r.check_suite_id,
                    workflow_id=r.workflow_id,
                    event=r.event,
                    status=r.status,
                    started_at=r.run_started_at,
                    branch=r.head_branch,
                    pulls=tuple(p.number for p in r.pull_requests),
                )
                for r in _parse(_WorkflowRuns, answer).workflow_runs
            ]

        path = f"/repos/{owner}/{name}/actions/runs"
        return await self._read_list(path, {"head_sha": sha}, runs, MAX_CHECKS)

    async def commit_statuses(self, repo: str, sha: str) -> list[CommitStatus]:
        """The newest status of each context of a commit, at most
        ``MAX_CHECKS`` (needs "Commit statuses: read")."""

        def statuses(answer: object) -> list[CommitStatus]:
            return [
                CommitStatus(context=s.context, state=s.state, url=self._on_host(s.target_url))
                for s in _parse(_CombinedStatus, answer).statuses
            ]

        path = f"{self._commit_path(repo, sha)}/status"
        return await self._read_list(path, {}, statuses, MAX_CHECKS)

    async def ruleset_checks(self, repo: str, branch: str) -> list[RequiredCheck]:
        """The checks the active rulesets (the organisation's too) require on
        ``branch`` (needs "Metadata: read")."""
        owner, name = repo_slug(repo, self.settings)

        def rules(answer: object) -> list[list[RequiredCheck]]:
            # One entry per rule, so the paging sees how long GitHub's page was.
            return [_rule_checks(rule) for rule in _parse_list(_Rule, answer)]

        path = f"/repos/{owner}/{name}/rules/branches/{quote(_branch(branch), safe='/')}"
        found = await self._read_list(path, {}, rules, MAX_CHECKS)
        return [check for checks in found for check in checks]

    async def protection_checks(self, repo: str, branch: str) -> list[RequiredCheck]:
        """The checks the classic branch protection of ``branch`` requires
        (needs "Contents: read"; the protection API itself would need
        administration rights). None for a branch that does not exist."""
        owner, name = repo_slug(repo, self.settings)

        def required(answer: object) -> list[RequiredCheck]:
            protection = _parse(_Branch, answer).protection
            checks = None if protection is None else protection.required_status_checks
            if checks is None or checks.enforcement_level == "off":
                return []
            # ``checks`` names the App too; ``contexts`` is the older shape.
            named = {c.context for c in checks.checks}
            return [_required(c.context, c.app_id) for c in checks.checks] + [
                RequiredCheck(context) for context in checks.contexts if context not in named
            ]

        path = f"/repos/{owner}/{name}/branches/{quote(_branch(branch), safe='/')}"
        try:
            # A single object, read like a list to get the conditional request.
            found = await self._read_list(path, {}, lambda a: [required(a)], LIST_PER_PAGE)
        except GitHubError as exc:
            if exc.status == 404:
                return []
            raise
        return found[0]

    def pull_checks_url(self, repo: str, number: int) -> str:
        owner, name = repo_slug(repo, self.settings)
        return f"https://{self.settings.github_host}/{owner}/{name}/pull/{_number(number)}/checks"

    def _commit_path(self, repo: str, sha: str) -> str:
        owner, name = repo_slug(repo, self.settings)
        if _SHA.fullmatch(sha) is None:
            raise GitHubError("not a commit id (40 lowercase hexadecimal characters)")
        return f"/repos/{owner}/{name}/commits/{sha}"

    async def submit_review(
        self,
        repo: str,
        number: int,
        *,
        commit_sha: str,
        event: ReviewEvent,
        body: str | None,
        comments: list[ReviewCommentIn],
    ) -> SubmittedReview:
        """Post one review of the pull request at ``commit_sha``, with its line comments."""
        owner, name = repo_slug(repo, self.settings)
        payload: dict[str, Any] = {
            "commit_id": commit_sha,
            "event": event.value,
            "comments": [
                {"path": c.path, "line": c.line, "side": c.side.value, "body": c.body}
                for c in comments
            ],
        }
        if body is not None:
            payload["body"] = body
        path = f"/repos/{owner}/{name}/pulls/{_number(number)}/reviews"
        review = _parse(_Review, await self._api("POST", path, body=payload))
        return SubmittedReview(review_id=review.id, url=self._html_url(review.html_url))

    async def merge_pull(self, repo: str, number: int, *, head_sha: str) -> None:
        """Merge the pull request, only while its head is still ``head_sha``
        (GitHub refuses with 409 when it moved, 405 when it cannot merge)."""
        owner, name = repo_slug(repo, self.settings)
        path = f"/repos/{owner}/{name}/pulls/{_number(number)}/merge"
        await self._api("PUT", path, body={"sha": head_sha})

    async def tarball(self, repo: str, sha: str) -> bytes:
        """``save_tarball``, in memory."""
        archive = io.BytesIO()
        await self.save_tarball(repo, sha, archive)
        return archive.getvalue()

    async def save_tarball(self, repo: str, sha: str, out: BinaryIO) -> None:
        """Write the gzip'd tar of ``repo`` at commit ``sha`` to ``out``, at
        most ``MAX_TARBALL_BYTES``.

        Raises:
            GitHubError: ``sha`` is not a full commit id, GitHub refused, the
                archive is too large, or the download was sent somewhere
                Beacon does not go.
            GitHubUnavailable: GitHub is off, unreachable or too slow.
        """
        owner, name = repo_slug(repo, self.settings)
        if _SHA.fullmatch(sha) is None:
            raise GitHubError("not a commit id (40 lowercase hexadecimal characters)")
        token = await self._installation_token()
        path = f"/repos/{owner}/{name}/tarball/{sha}"
        try:
            async with asyncio.timeout(TARBALL_TIMEOUT_SECONDS):
                await self._download_tarball(path, token, out)
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise _unreachable(exc) from None
        except TimeoutError:
            raise GitHubUnavailable("GitHub did not send the repository archive in time") from None
        except GitHubError as exc:
            if exc.status == 401:
                self._token = None  # as in _api: the next call buys a new one
            raise

    # --- answers to values ---------------------------------------------------------------

    def _pull(self, pull: _Pull) -> PullRequest:
        if pull.merged_at is not None:
            state = PrState.MERGED
        elif pull.state == "open":
            state = PrState.OPEN
        else:
            state = PrState.CLOSED
        return PullRequest(
            repo_id=pull.base.repo.id,
            number=pull.number,
            url=self._html_url(pull.html_url),
            state=state,
            head_sha=pull.head.sha,
            head_ref=pull.head.ref,
            base_ref=pull.base.ref,
            title=pull.title,
            author=pull.user.login if pull.user is not None else None,
            draft=pull.draft,
            from_fork=pull.head.repo is None or pull.head.repo.id != pull.base.repo.id,
            created_at=pull.created_at,
            updated_at=pull.updated_at,
            closed_at=pull.closed_at,
            merged_at=pull.merged_at,
            body=pull.body or "",
        )

    def _on_host(self, url: str | None) -> str | None:
        """``url`` when it is a page on the GitHub host, else None: a status may
        link anywhere its author likes."""
        if url is None or not url.startswith(f"https://{self.settings.github_host}/"):
            return None
        return url

    def _html_url(self, url: str) -> str:
        """``url`` if it is a page on the configured GitHub host: the panel
        links to it, so it must not point anywhere else."""
        if not url.startswith(f"https://{self.settings.github_host}/"):
            raise GitHubError("GitHub's answer is not what Beacon expected (a link elsewhere)")
        return url

    def _download_url(self, location: str) -> httpx2.URL:
        """Where GitHub redirected a download, if Beacon may go there: https,
        no credentials, on ``codeload.<github_host>`` or on the API's own
        origin (GitHub Enterprise). Parsed by the HTTP client's own parser, so
        the host checked is the host connected to."""
        try:
            url = httpx2.URL(location)
        except httpx2.InvalidURL:
            url = httpx2.URL()  # an empty URL: refused below like any other
        if url.scheme == "https" and not url.userinfo:
            download_host = f"codeload.{self.settings.github_host.lower()}"
            if (url.host == download_host and url.port is None) or self._is_api_origin(url):
                return url
        # Never the location itself: a signed URL is a credential.
        raise GitHubError(
            "GitHub redirected the download to a host Beacon does not accept",
            status=HTTP_FOUND,
        )

    def _is_api_origin(self, url: httpx2.URL) -> bool:
        api = httpx2.URL(self.settings.github_api_url)
        return (url.scheme, url.host, url.port) == (api.scheme, api.host, api.port)

    # --- HTTP --------------------------------------------------------------------------

    def _client(self) -> httpx2.AsyncClient:
        if self._http is None:
            self._http = httpx2.AsyncClient(
                base_url=self.settings.github_api_url,
                transport=self.transport,
                timeout=REQUEST_TIMEOUT_SECONDS,
                follow_redirects=False,
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": API_VERSION,
                    "User-Agent": "beacon",
                },
            )
        return self._http

    async def _api(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> object:
        """An API call with the installation token; GitHub's parsed JSON."""
        return (await self._authorised(method, path, params=params, body=body)).body

    async def _read_list[T](
        self, path: str, params: dict[str, str], parse: Callable[[object], list[T]], limit: int
    ) -> list[T]:
        """Every page of a polled list, at most ``limit`` items. A page GitHub
        says is unchanged costs none of the hourly limit and is not parsed again."""
        items: list[T] = []
        for page in range(1, limit // LIST_PER_PAGE + 1):
            batch = await self._read_page(path, params, page, parse)
            items.extend(batch)
            if len(batch) < LIST_PER_PAGE:
                return items
        log.info("%s: only the first %s are read", path, len(items))
        return items

    async def _read_page[T](
        self, path: str, params: dict[str, str], page: int, parse: Callable[[object], list[T]]
    ) -> list[T]:
        # The parameters are part of what was asked: without them one commit's
        # Actions runs would replace another's ETag.
        key = path, urlencode(params), page
        etag, held = self._pages.get(key, (None, []))
        query = {**params, "per_page": str(LIST_PER_PAGE), "page": str(page)}
        answer = await self._authorised("GET", path, params=query, etag=etag)
        if answer.not_modified:
            return held
        items = parse(answer.body)
        if answer.etag is not None:
            self._pages.pop(key, None)
            self._pages[key] = (answer.etag, items)
            if len(self._pages) > MAX_CACHED_PAGES:
                del self._pages[next(iter(self._pages))]
        return items

    async def _authorised(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        etag: str | None = None,
    ) -> _Answer:
        token = await self._installation_token()
        try:
            return await self._send(method, path, token=token, params=params, body=body, etag=etag)
        except GitHubError as exc:
            if exc.status == 401:
                # GitHub no longer takes the token (revoked, or its clock
                # disagrees): the next call buys a new one.
                self._token = None
            raise

    async def _send(
        self,
        method: str,
        path: str,
        *,
        token: str,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        etag: str | None = None,
    ) -> _Answer:
        headers = _bearer(token)
        if etag is not None:
            headers["If-None-Match"] = etag
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT_SECONDS),
                self._client().stream(
                    method, path, params=params, json=body, headers=headers
                ) as response,
            ):
                # First: the HTTP client counts every 3xx as a redirect.
                if etag is not None and response.status_code == HTTP_NOT_MODIFIED:
                    return _Answer(None, not_modified=True)
                if response.is_redirect:
                    raise GitHubError(
                        f"GitHub answered with a redirect (HTTP {response.status_code}), "
                        "which Beacon does not follow: check BEACON_GITHUB_API_URL",
                        status=response.status_code,
                    )
                raw = await _read_capped(response)
        # InvalidURL is not an HTTPError: an address the client cannot parse
        # would otherwise escape as an exception with the URL in it.
        except (httpx2.HTTPError, httpx2.InvalidURL, TimeoutError) as exc:
            raise _unreachable(exc) from None
        if not response.is_success:
            raise _refusal(response.status_code, response.headers, raw)
        if not raw:
            return _Answer(None)
        try:
            return _Answer(json.loads(raw), response.headers.get("etag"))
        except ValueError:  # JSONDecodeError and bad UTF-8 are both ValueErrors
            raise GitHubError("GitHub's answer is not JSON") from None

    async def _download_tarball(self, path: str, token: str, out: BinaryIO) -> None:
        """Ask the API for the archive, then follow its one redirect."""
        async with self._client().stream("GET", path, headers=_bearer(token)) as response:
            if not response.is_redirect:
                return await _archive(response, out)
            target = self._download_url(response.headers.get("location", ""))
        # The signed URL needs no token; it goes along only to the API itself.
        headers = _bearer(token) if self._is_api_origin(target) else {}
        async with self._client().stream("GET", target, headers=headers) as response:
            if response.is_redirect:
                raise GitHubError(
                    "GitHub's download host answered with another redirect, "
                    "which Beacon does not follow",
                    status=response.status_code,
                )
            await _archive(response, out)

    async def _installation_token(self) -> str:
        if not self.settings.github_enabled:
            raise GitHubUnavailable("GitHub is not enabled (BEACON_GITHUB_ENABLED)")
        async with self._token_lock:
            now = utcnow()
            if self._token is not None and self._token[1] - TOKEN_REFRESH_MARGIN > now:
                return self._token[0]
            self._token = await self._buy_token(now)
            return self._token[0]

    async def _buy_token(self, now: datetime) -> tuple[str, datetime]:
        installation = self.settings.github_installation_id
        if installation is None:
            raise GitHubUnavailable("the GitHub App is not configured")
        path = f"/app/installations/{int(installation)}/access_tokens"
        app_jwt = await self._app_jwt(now)
        try:
            answer = _parse(_Token, (await self._send("POST", path, token=app_jwt)).body)
        except GitHubUnavailable as exc:
            # Not ``GitHubUnanswered``: without a token no other request works either.
            raise GitHubUnavailable(exc.message, status=exc.status) from None
        except GitHubError as exc:
            # A refused JWT is a configuration problem (wrong App id, key or
            # installation), not something the caller did.
            raise GitHubUnavailable(
                f"GitHub refused the App's credentials: {exc.message}", status=exc.status
            ) from None
        return answer.token, answer.expires_at

    async def _app_jwt(self, now: datetime) -> str:
        """The App's signed JWT. The key file is read here, on each purchase
        (about once an hour), so a replaced key needs no restart."""
        app_id = self.settings.github_app_id
        key_file = self.settings.github_private_key_file
        if not app_id or key_file is None:
            raise GitHubUnavailable("the GitHub App is not configured")
        try:
            key = await asyncio.to_thread(key_file.read_bytes)
        except OSError:
            raise GitHubUnavailable("cannot read the GitHub App's private key file") from None
        claims = {
            "iat": int((now - JWT_BACKDATE).timestamp()),
            "exp": int((now + JWT_LIFETIME).timestamp()),
            "iss": app_id,
        }
        try:
            return jwt.encode(claims, key, algorithm="RS256")
        # from None: the cause could quote the key material.
        except (ValueError, TypeError, jwt.PyJWTError):
            raise GitHubUnavailable(
                "the GitHub App's private key is not a usable RSA key"
            ) from None


# --- helpers -------------------------------------------------------------------------------


async def _read_capped(response: httpx2.Response) -> bytes:
    """The body, refusing one over ``MAX_RESPONSE_BYTES``."""
    body = io.BytesIO()
    await _copy_capped(response, body, MAX_RESPONSE_BYTES)
    return body.getvalue()


async def _copy_capped(response: httpx2.Response, out: BinaryIO, limit: int) -> None:
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > limit:
            raise GitHubError("GitHub's answer is too large")
        out.write(chunk)


async def _archive(response: httpx2.Response, out: BinaryIO) -> None:
    """An archive download's body into ``out``, or GitHub's refusal as an error."""
    if not response.is_success:
        raise _refusal(response.status_code, response.headers, await _read_capped(response))
    await _copy_capped(response, out, MAX_TARBALL_BYTES)


def ends_run(exc: GitHubError) -> bool:
    """No other request would work now either: GitHub is off, there is no
    token (or it is refused), or the rate limit is used up."""
    if isinstance(exc, GitHubUnanswered):
        return False
    return isinstance(exc, GitHubUnavailable) or exc.status == 401


def _required(context: str, app_id: int | None) -> RequiredCheck:
    # -1 (branch protection) means any App.
    return RequiredCheck(context, None if app_id is None or app_id < 0 else app_id)


def _rule_checks(rule: _Rule) -> list[RequiredCheck]:
    if rule.type != "required_status_checks":
        return []
    parameters = _parse(_RuleParameters, rule.parameters or {})
    return [_required(c.context, c.integration_id) for c in parameters.required_status_checks]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _unreachable(exc: Exception) -> GitHubUnavailable:
    """A transport failure as a sentence (the class, never its text: some
    carry the URL)."""
    if isinstance(exc, httpx2.TimeoutException | TimeoutError):
        return GitHubUnanswered("GitHub did not answer in time")
    return GitHubUnanswered("cannot reach GitHub")


def _refusal(status: int, headers: httpx2.Headers, raw: bytes) -> GitHubError:
    # The hourly limit answers 403 with none remaining, the one against bursts
    # 403 with the seconds to wait.
    if status == HTTP_TOO_MANY_REQUESTS or (
        status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)
    ):
        return GitHubUnavailable("GitHub's rate limit is used up; try again later", status=status)
    if status >= 500:
        return GitHubUnanswered(f"GitHub answered HTTP {status}", status=status)
    if status == 401:
        return GitHubError("GitHub refused the App's token (HTTP 401)", status=status)
    if status == 403:
        return GitHubError(
            "the GitHub App may not do this (HTTP 403): check its permissions and "
            "that it is installed on the repository",
            status=status,
        )
    if status == 404:
        return GitHubError(
            "not found on GitHub (HTTP 404), or the GitHub App is not installed on the repository",
            status=status,
        )
    # 405 and 409: a merge GitHub will not do (a required check, a moved head).
    if status in (HTTP_METHOD_NOT_ALLOWED, HTTP_CONFLICT, HTTP_UNPROCESSABLE):
        return GitHubError(
            f"GitHub refused the request (HTTP {status}): {_message(raw)}", status=status
        )
    return GitHubError(f"GitHub answered HTTP {status}", status=status)


def _message(raw: bytes) -> str:
    """GitHub's ``message`` (and its first error's), on one short line."""
    try:
        answer = json.loads(raw)
    except ValueError:
        return "no reason given"
    if not isinstance(answer, dict):
        return "no reason given"
    parts = [answer.get("message")]
    errors = answer.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0]
        parts.append(first.get("message") if isinstance(first, dict) else first)
    text = "; ".join(p for p in parts if isinstance(p, str) and p)
    text = one_line(text)  # no line breaks or control characters
    return text[:MAX_GITHUB_MESSAGE_CHARS] or "no reason given"


def _parse[M: BaseModel](model: type[M], answer: object) -> M:
    try:
        return model.model_validate(answer)
    except ValidationError:
        raise GitHubError("GitHub's answer is not what Beacon expected") from None


def _parse_list[M: BaseModel](model: type[M], answer: object) -> list[M]:
    if not isinstance(answer, list):
        raise GitHubError("GitHub's answer is not what Beacon expected")
    return [_parse(model, item) for item in answer]


def _file(item: _File) -> PrFile:
    return PrFile(
        path=item.filename,
        previous_path=item.previous_filename,
        status=item.status,
        additions=item.additions,
        deletions=item.deletions,
        patch=item.patch,
    )


_shared: dict[int, GitHubClient] = {}


def shared(settings: Settings) -> GitHubClient:
    """A process-wide client for code without an app (the worker's jobs).
    Keyed by the settings object, so tests with their own settings get their
    own client."""
    client = _shared.get(id(settings))
    if client is None or client.settings is not settings:
        client = _shared[id(settings)] = GitHubClient(settings)
    return client
