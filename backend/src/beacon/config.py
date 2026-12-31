"""Application settings, read from environment variables.

Every setting is an env var prefixed with ``BEACON_`` (``database_url`` is read
from ``BEACON_DATABASE_URL``). pydantic-settings parses and validates them once,
so the rest of the code receives typed values instead of raw strings.
"""

import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from beacon.agents.protocol import REVIEW_MODEL, ReviewModel, searches_the_web
from beacon.ai.endpoints import (
    CALLER_ALERT,
    CALLER_CHAT,
    CALLER_REVIEW,
    CALLER_SPEC,
    CALLER_SUMMARY,
    LOCAL,
    OPENROUTER,
    EndpointName,
    parse_purposes,
)
from beacon.ai.model_notes import DEFAULT_MODEL_NOTE, FAST_MODEL_NOTE, parse_model_notes
from beacon.domain.status import MAX_STALE_AFTER_SECONDS, MIN_STALE_AFTER_SECONDS
from beacon.limits import DEFAULT_MAX_BODY_BYTES
from beacon.security import origin_of
from beacon.specs.tiers import MODEL_TIERS, ModelTier, parse_tier_models

# What an address may look like before it is pasted into a shell command.
# Deliberately strict: no quotes, spaces or `$`, so a generated command cannot
# be turned into a different one.
SHELL_SAFE_URL = re.compile(
    r"https?://(?:[A-Za-z0-9.\-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?(?:/[A-Za-z0-9._~\-/]*)?"
)
# A 1Password secret reference, ``op://vault/item[/section]/field``, with the
# characters ``op`` accepts there; no quotes or `$` (it is single-quoted in a
# shell command).
OP_REFERENCE = r"^op://[A-Za-z0-9 ._-]+(/[A-Za-z0-9 ._-]+){2,3}$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BEACON_",
        env_file=".env",
        extra="ignore",
        # compose.yaml passes a variable you did not set as an empty string.
        # Read that as "not set", so the default below applies.
        env_ignore_empty=True,
    )

    # SQLAlchemy URL. The "+asyncpg" part selects the async driver; Alembic
    # uses the same URL, so there is exactly one place to configure the DB.
    # The default has no user or password on purpose: set the whole URL (compose
    # does), or let asyncpg read PGUSER and PGPASSWORD (or ~/.pgpass).
    database_url: str = "postgresql+asyncpg://localhost:5432/beacon"

    # How long /api/health waits for the database before reporting it down.
    db_health_timeout_seconds: float = 2.0

    # Directory with the built web panel (frontend/dist). Unset in local
    # development, where Vite serves the panel itself and proxies /api here.
    static_dir: Path | None = None

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # --- ingest -------------------------------------------------------------
    # Shared secret reporters use to mint per-session HMAC tokens (same scheme
    # and same variable as Beacon v1, so already-wired machines keep working).
    # Unset means HMAC tokens are refused, never accepted with a default key.
    # SecretStr keeps the value out of reprs, logs and tracebacks; read it
    # with `.get_secret_value()`.
    ingest_secret: SecretStr | None = None

    # A live session that has not reported for this long is shown as stale
    # (and loses its task lease). The default: a project may set its own
    # (projects.stale_after_seconds, through PATCH /api/projects/{slug}).
    stale_after_seconds: int = Field(
        default=900, ge=MIN_STALE_AFTER_SECONDS, le=MAX_STALE_AFTER_SECONDS
    )

    # --- panel login --------------------------------------------------------
    # scrypt hash of the panel password, made by `beacon-hash-password`.
    # Unset (or no secret_key) means the panel refuses every request: an
    # unconfigured deployment is closed, not open.
    panel_password_hash: SecretStr | None = None
    # Signs the login cookie. Any long random string (`openssl rand -hex 32`).
    # Changing it logs everyone out.
    secret_key: SecretStr | None = None
    login_max_age_days: int = Field(default=30, gt=0)
    # Mark the login cookie Secure (HTTPS only) even when the request looks like
    # plain http: set it behind a TLS proxy. Off, the cookie is Secure whenever
    # the request came over HTTPS, so a plain-http LAN install can still log in.
    cookie_secure: bool = False

    # --- request limits -----------------------------------------------------
    # Largest accepted request body. See beacon.limits for how the default
    # was chosen; raise it only if legitimate requests are rejected with 413.
    max_body_bytes: int = Field(default=DEFAULT_MAX_BODY_BYTES, gt=0)

    # --- enrollment ---------------------------------------------------------
    # The address machines use to reach Beacon, baked into the install
    # command. Unset: taken from each request (the address the panel was
    # opened at), which is right unless a proxy hides the real one.
    public_url: str | None = None
    # Where the reporter files served by /reporter/* live. Unset: the
    # repository's reporter/ directory (development), /app/reporter in the image.
    reporter_dir: Path = Path(__file__).resolve().parents[3] / "reporter"

    # --- hook output ------------------------------------------------------
    # What Beacon may answer to a hook (POST /events with the
    # X-Beacon-Hook-Output header). Every switch is off until turned on:
    # text injected into a running session is the most sensitive thing
    # Beacon does, so a fresh deployment injects nothing.
    # Board directives (task briefs, replies to a session) on SessionStart /
    # Stop / UserPromptSubmit.
    directives_enabled: bool = False
    # Auto-allow permission prompts for tools a task was granted.
    permissions_enabled: bool = False
    # How long an undelivered Board directive (a brief, a reply) waits for a
    # hook that can carry it before it expires.
    directive_ttl_seconds: int = Field(default=3600, ge=60)
    # How long the tool grants made when a task with permitted_tools is
    # assigned last (they also end when the task is released).
    tool_grant_ttl_seconds: int = Field(default=1800, ge=60, le=86_400)
    # The longest grant answer_permission may make (a human approving one
    # tool for the session's next requests).
    permission_answer_ttl_seconds: int = Field(default=600, ge=60, le=86_400)
    # How often the worker takes tasks back from sessions that went quiet
    # (their project's threshold, else stale_after_seconds) or ended.
    lease_sweep_interval_seconds: float = Field(default=60, gt=0)
    # Tasks one session may file in an hour (MCP task_create); more are refused.
    task_create_per_hour: int = Field(default=10, ge=1)
    # The agent ledger's digest on SessionStart.
    ledger_digest_enabled: bool = False
    # The one-time "log what you found" nudge on Stop. Off by default: it
    # keeps a session going for one more turn.
    ledger_nudge_enabled: bool = False
    # ... sent only to sessions with at least this many events and no entry.
    ledger_nudge_min_events: int = Field(default=20, ge=1)
    # Tell a starting session its Beacon session id and project.
    hook_project_notice: bool = False
    # How long stored hook answers are kept for replaying retried POSTs.
    hook_outputs_retention_days: int = Field(default=7, ge=1)
    # Sessions silent this long are archived by the worker (and stopped on their
    # machine). At least 7 days: the longest staleness threshold, so the lease
    # sweep has always taken a session's task back first.
    session_archive_after_days: int = Field(default=7, ge=7, le=3650)

    # --- agent ledger -----------------------------------------------------------
    # `status` entries are visible this many days ...
    ledger_status_ttl_days: int = Field(default=7, ge=1, le=365)
    # ... and their day partitions are dropped after this many.
    ledger_ephemeral_retention_days: int = Field(default=30, ge=1, le=3650)
    # Appends per session per minute (429 beyond).
    ledger_append_per_min: int = Field(default=30, ge=1)
    # A checkpoint is written after this many new entries (and at most once
    # a day otherwise, when anything changed).
    ledger_checkpoint_every: int = Field(default=200, ge=10)

    # --- knowledge base (KB link, docs/kb.md) ----------------------------------
    # Off until configured: no URL means no KB traffic at all.
    # Where Beacon reads the KB: a SilverBullet ``.fs`` API base
    # (``http://kb.example:3000/.fs``) or a markdown folder (``file:///kb``).
    kb_url: str | None = None
    # Where Beacon writes (its own ``80-Agents/`` pages and new ADRs).
    # Normally the same as kb_url; unset means Beacon only reads.
    kb_write_url: str | None = None
    # Sent as ``Authorization: Bearer`` on every request to kb_url and
    # kb_write_url: a SilverBullet that requires a login (``SB_AUTH_TOKEN``,
    # or an account's API token). Unset: no header.
    kb_token: SecretStr | None = None
    # A kb-search style semantic search API (``GET /search?q=&n=``). Unset:
    # no ``kb_search`` MCP tool.
    kb_search_url: str | None = None
    # Sent as ``Authorization: Bearer`` to kb_search_url. A secret, never a
    # part of the URL (URLs end up in logs).
    kb_search_token: SecretStr | None = None
    # Where a human opens a page (the KB's web UI); used for links in the
    # panel. Unset: page paths are shown as plain text.
    kb_browse_url: str | None = None
    # Add a "Project knowledge" section (accepted ADRs, canonical pages) to
    # the SessionStart answer of sessions in a linked project. Off by
    # default, like every other hook switch.
    kb_pointers_enabled: bool = False
    # The KB's own MCP server (silverbullet-mcp, say), which agents connect
    # to themselves. Beacon never calls it: the Machines page shows the
    # commands that add it to omp and Claude Code on a machine.
    kb_mcp_url: str | None = None
    # The server's name in the agents' MCP configuration.
    kb_mcp_name: str = Field(default="kb", pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    # Where a machine gets the server's bearer token: a 1Password secret
    # reference (``op://vault/item/field``) the commands read with ``op
    # read``. Not a secret itself. Unset: the commands send no token.
    kb_mcp_token_ref: str | None = Field(default=None, pattern=OP_REFERENCE)

    # --- LLM call traces (Arize Phoenix) ---------------------------------------------
    # Off until configured: no URL means Beacon never contacts a tracing
    # server. The base URL of the Phoenix HTTP API as Beacon's own
    # containers reach it (``http://phoenix:6006``).
    phoenix_url: str | None = None
    # Sent as ``Authorization: Bearer``. Optional: a Phoenix without
    # authentication needs none. A read-only key is enough.
    phoenix_api_key: SecretStr | None = None
    # The Phoenix project the LLM calls are read from.
    phoenix_project: str = "default"
    # Where a human opens Phoenix in a browser (it may differ from
    # phoenix_url). Unset: the panel shows no links into Phoenix.
    phoenix_browse_url: str | None = None
    # Beacon's own requests to OpenRouter pass no model proxy, so no proxy
    # traces them. On: Beacon sends each one to phoenix_url as a span of
    # phoenix_project itself, its text masked (docs/observability.md). Needs
    # phoenix_url; nothing else is ever exported.
    phoenix_export_openrouter: bool = False
    # The key those spans are sent with (Bearer). The read key above belongs to
    # a read-only user, which Phoenix does not let write: use the export key
    # docker/phoenix-keys.sh makes. Optional for a Phoenix without login.
    phoenix_export_api_key: SecretStr | None = None

    # --- MCP ------------------------------------------------------------------
    # Serve Beacon's MCP tools at /mcp. On by default, unlike the hook
    # switches above: every call still needs an enrolled machine's token (or
    # one of that machine's sessions), so a deployment with no machines
    # exposes nothing. Set to false to make /mcp a plain 404.
    mcp_enabled: bool = True

    # --- AI chat and retrieval (docs/ai.md) -----------------------------------
    # Any OpenAI-compatible endpoint (LiteLLM, llama.cpp, Ollama, a hosted
    # API): ``https://llm.example/v1``. Unset means AI is off: no chat, no
    # embeddings, no model calls of any kind, and everything else works.
    ai_base_url: str | None = None
    # Sent as the bearer token. Optional: a local server may need none.
    ai_api_key: SecretStr | None = None
    # The orchestrator's model (the chat). Required once ai_base_url is set.
    ai_model: str | None = None
    # One-line alert summaries and chat summaries. Unset: ai_model.
    ai_fast_model: str | None = None
    # Embeddings for search_history. Unset: history search is full-text only.
    ai_embed_model: str | None = None
    # The models offered in the chat's per-conversation switch,
    # comma-separated. Unset: only ai_model.
    ai_models: str | None = None
    # One line about each offered model for the chat's model picker:
    # ``model=description; model=description`` (docs/ai.md). Defaults: the
    # default and the fast model say what their role is, others say nothing.
    ai_model_notes: str | None = None
    # The model of each tier an execution spec suggests (docs/specs.md):
    # ``fast=…,standard=…,strong=…``, any subset. Defaults: fast is the fast
    # model, standard is ai_model, strong is unset. Each name must be one of
    # ai_models (or the fast model).
    ai_tier_models: str | None = None
    # Execution spec generations the operator may ask for in an hour (each is
    # one model call over the project's context); more are refused (429).
    spec_generate_per_hour: int = Field(default=30, ge=1)
    # ADR draft generations the operator may ask for in an hour (each is one
    # model call over the decision's change trail); more are refused (429).
    adr_generate_per_hour: int = Field(default=30, ge=1)
    # Summaries of long texts the operator may have written in an hour (each is
    # one short model call; a stored one costs nothing); more are refused (429).
    tldr_per_hour: int = Field(default=60, ge=1)
    # Prompt budgets in tokens, per model class (local models differ).
    ai_context_tokens: int = Field(default=32768, ge=2048)
    ai_fast_context_tokens: int = Field(default=16384, ge=2048)
    # Prepended to search *queries* only, never to stored documents. Some
    # embedders want an instruction there (Qwen3-Embedding does); most want
    # nothing.
    ai_embed_query_prefix: str = ""
    # How long a proposal waits for a click before it expires
    # (answer_permission uses permission_answer_ttl_seconds instead).
    ai_proposal_ttl_seconds: int = Field(default=86_400, ge=60)
    # Chat turns run in the worker (docs/ai.md#the-chat-loop). How many of the
    # local endpoint's may run at once (a local model is often one GPU); more
    # wait as "queued". OpenRouter's have a limit of their own, below.
    ai_max_running_turns: int = Field(default=1, ge=1, le=64)
    # How long a chat model may stay silent before its first token. A large
    # reasoning model may need more.
    ai_first_token_timeout_seconds: int = Field(default=120, ge=10, le=21_600)
    # The longest one turn may run, every round and tool call included.
    ai_turn_timeout_seconds: int = Field(default=1800, ge=60, le=21_600)

    # --- OpenRouter: a second model endpoint (docs/ai.md#openrouter) ----------
    # OpenAI-compatible, hosted by a third party, used *next to* the endpoint
    # above, never instead of it and never as its fallback. All three of the
    # key, the models and the purposes are needed together; none set means no
    # OpenRouter traffic at all. It also needs the local endpoint above: its
    # models join the picker, and the default model and the embeddings stay local.
    openrouter_api_key: SecretStr | None = None
    # The models offered from OpenRouter, comma-separated, in OpenRouter's own
    # ids (``anthropic/claude-sonnet-4.5``). A name must not also be a local one.
    openrouter_models: str | None = None
    # The purposes a request may go to OpenRouter for, comma-separated: any of
    # beacon.chat (always needed: the models join the chat's picker),
    # beacon.alert, beacon.summary, beacon.spec, beacon.adr, beacon.tldr
    # (the long texts the operator has summarized), beacon.review (a pull
    # request's diff, for the brief of its review). A third party reads what
    # is sent, so the operator names them; nothing else goes there.
    openrouter_purposes: str | None = None
    # Unset: https://openrouter.ai/api/v1 (a proxy in front of it may differ).
    openrouter_base_url: str | None = None
    # OpenRouter's optional attribution headers (HTTP-Referer and X-Title);
    # sent only when set.
    openrouter_referer: str | None = None
    openrouter_title: str | None = None
    # The prompt budget in tokens of an OpenRouter model (docs/ai.md).
    openrouter_context_tokens: int = Field(default=32768, ge=2048)
    # How many chat turns on OpenRouter models may run at once; more wait.
    openrouter_max_running_turns: int = Field(default=6, ge=1, le=64)

    # --- machine agent (docs/agent.md) -----------------------------------------
    # The master switch for beacon-agent connections. Off: /api/agent/ws
    # refuses every agent and nothing can be dispatched, whatever the
    # per-machine toggles say. Each machine must also be enabled in the panel.
    agent_enabled: bool = False
    # How long a write action (start, send, stop) may wait to be delivered
    # and acknowledged before it expires; it is never run later than this.
    agent_action_ttl_seconds: int = Field(default=60, ge=10, le=600)
    # The same for list_sessions (a read, useless when late).
    agent_list_ttl_seconds: int = Field(default=15, ge=5, le=600)
    # A session started for a task (the Assign dialog's "New session") that
    # has not reported this long after the start is given up on; the task
    # stays queued.
    task_start_timeout_seconds: int = Field(default=600, ge=60, le=3600)

    # --- GitHub App: pull requests and reviews (docs/github.md) ---------------
    # The master switch. Off: Beacon never calls GitHub; tasks still get their
    # branch name in the brief, but no pull request is found, opened or reviewed.
    github_enabled: bool = False
    # GitHub's REST API (GitHub Enterprise: https://<host>/api/v3).
    github_api_url: str = "https://api.github.com"
    # The host normalised remotes of reviewable repositories start with.
    github_host: str = "github.com"
    # The App's id, its private key (a PEM file, mounted read-only) and the
    # id of its installation on the account that owns the repositories.
    github_app_id: str | None = None
    github_private_key_file: Path | None = None
    github_installation_id: int | None = None
    # How often the worker reads the open pull requests of every repository the
    # App is installed on.
    github_pr_poll_seconds: int = Field(default=120, ge=30, le=3600)

    # --- reviews of pull requests (docs/github.md#reviews) --------------------
    # They run on a machine whose agent takes ``review_pull``, so they need
    # agent_enabled too. Models are named as OMP names them (provider/model) and
    # use that machine's login. The one of a single review, and of the first two
    # of a full one ...
    review_model: ReviewModel = "anthropic/claude-opus-5-6"
    # ... and the second opinion of a full review, which never gets the brief.
    review_second_model: ReviewModel = "openrouter/deepseek/deepseek-v4.1-flash-1214"
    # The machine that runs them, by name. Unset: any that can.
    review_machine: str | None = None
    # Review every open pull request without being asked.
    review_auto: bool = False
    # Writes the brief a reviewer reads first: one of OpenRouter's models, by
    # OpenRouter's own id. No brief unless openrouter_purposes names beacon.review.
    review_brief_model: str = "deepseek/deepseek-v4.1-flash-1214"

    # --- worker -------------------------------------------------------------
    # How long the worker sleeps when no job is due.
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    # A claimed job is leased this long, renewed at least every 15 s while it
    # runs; a worker that dies mid-job loses it and another worker retries it
    # after the lease runs out. Until then a periodic job is not scheduled
    # again, so keep it short: 60 s is also when `healthcheck` calls a silent
    # worker dead.
    job_lease_seconds: float = Field(default=60, gt=0)
    # How long one attempt of a job may run, unless the job or its kind says
    # otherwise.
    job_timeout_seconds: float = Field(default=300, gt=0)
    # Touched on every loop and while a job runs; `beacon-worker healthcheck`
    # reads its age. Not in /tmp, where any local user could write it. Default:
    # the repository's backend/ (development, git-ignored); the image sets
    # /run/beacon/worker.heartbeat, in a directory only its user can write.
    worker_heartbeat_file: Path = Path(__file__).resolve().parents[2] / ".beacon-worker.heartbeat"
    # Where the migrations are described, so the worker can refuse to run
    # against an older schema. Unset: the repository's backend/alembic.ini
    # (development); /app/alembic.ini in the image.
    alembic_ini: Path = Path(__file__).resolve().parents[2] / "alembic.ini"

    # Code that checks a secret asks "is it None?", so a blank one must become
    # None: a key made from an empty string is one anybody can compute.
    # `env_ignore_empty` does not cover blanks made of spaces, or values passed
    # to Settings(...) directly. A "field validator" runs on each listed field
    # after pydantic has converted it to its type.
    @field_validator(
        "ingest_secret",
        "panel_password_hash",
        "secret_key",
        "kb_token",
        "kb_search_token",
        "ai_api_key",
        "phoenix_api_key",
        "phoenix_export_api_key",
        "openrouter_api_key",
    )
    @classmethod
    def blank_secret_is_unset(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        return value

    @field_validator("openrouter_models", "openrouter_purposes", "openrouter_base_url")
    @classmethod
    def blank_openrouter_text_is_unset(cls, value: str | None) -> str | None:
        return None if value is None or not value.strip() else value.strip()

    @field_validator("review_machine")
    @classmethod
    def blank_machine_is_any(cls, value: str | None) -> str | None:
        return None if value is None or not value.strip() else value.strip()

    @field_validator("review_model", "review_second_model", "review_brief_model")
    @classmethod
    def review_models_keep_their_guards(cls, value: str) -> str:
        if "abliterat" in value.lower():
            raise ValueError(f"{value} is an abliterated model, which Beacon is never pointed at")
        return value

    @field_validator("review_brief_model")
    @classmethod
    def brief_model_does_not_search(cls, value: str) -> str:
        # OpenRouter's id, so its provider goes in front for the reviews' rule.
        name = f"{OPENROUTER}/{value}"
        if not re.fullmatch(REVIEW_MODEL, name) or searches_the_web(name):
            raise ValueError("BEACON_REVIEW_BRIEF_MODEL is an OpenRouter model without web search")
        return value

    @field_validator("openrouter_referer", "openrouter_title")
    @classmethod
    def attribution_header_is_one_short_line(
        cls, value: str | None, info: ValidationInfo
    ) -> str | None:
        """A header value, so one line without control characters; blank is unset."""
        if value is None or not value.strip():
            return None
        value = value.strip()
        name = str(info.field_name).upper()
        if len(value) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError(f"BEACON_{name} is one line of at most 200 characters")
        return value

    @field_validator("public_url")
    @classmethod
    def public_url_is_an_http_address(cls, value: str | None) -> str | None:
        """Refused at start if it cannot work: it names the address machines
        use and the origin the panel may post from behind a proxy, and a value
        without a scheme would silently disable the latter."""
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        if origin_of(value) is None:
            raise ValueError("BEACON_PUBLIC_URL must be an http:// or https:// address")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def log_level_any_case(cls, value: object) -> object:
        # "debug" is what people type; the logging module wants upper case.
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("kb_mcp_url")
    @classmethod
    def kb_mcp_url_is_shell_safe(cls, value: str | None) -> str | None:
        """Pasted into shell commands on the Machines page, so held to the
        same pattern as the install command's address."""
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        if not SHELL_SAFE_URL.fullmatch(value):
            raise ValueError(
                "BEACON_KB_MCP_URL must be an http(s) address without quotes, spaces or $"
            )
        return value

    @field_validator("kb_url", "kb_write_url", "kb_search_url", "kb_browse_url")
    @classmethod
    def kb_url_scheme(cls, value: str | None) -> str | None:
        """A KB address is http(s) or file; anything else is refused at
        start, not at the first poll. A trailing slash is dropped so paths
        can be joined with one."""
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://", "file:///")):
            raise ValueError("a KB URL starts with http://, https:// or file:///")
        return value

    @field_validator(
        "ai_base_url",
        "openrouter_base_url",
        "github_api_url",
        "phoenix_url",
        "phoenix_browse_url",
    )
    @classmethod
    def http_url(cls, value: str | None, info: ValidationInfo) -> str | None:
        """An http(s) address, refused at start if it cannot work; blank is
        unset, and a trailing slash is dropped so paths can be joined with one."""
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            name = str(info.field_name).upper()
            raise ValueError(f"BEACON_{name} starts with http:// or https://")
        return value

    @field_validator("phoenix_project")
    @classmethod
    def blank_phoenix_project_is_the_default(cls, value: str) -> str:
        # "   " is not a project name; fall back like an unset variable does.
        return value.strip() or "default"

    @field_validator("phoenix_project")
    @classmethod
    def phoenix_project_has_no_slash(cls, value: str) -> str:
        # Refused at start: Phoenix decodes an escaped "/" before it matches its
        # routes, so no request can reach such a project (Phoenix answers with
        # its web page instead).
        if "/" in value:
            raise ValueError(
                "BEACON_PHOENIX_PROJECT cannot contain '/': "
                "Phoenix's API cannot reach such a project"
            )
        return value

    # A "model validator" runs once all fields are set, so it can check
    # fields against each other. mode="after" gets the built Settings.
    @model_validator(mode="after")
    def ai_needs_a_model(self) -> Self:
        if self.ai_base_url is not None and not (self.ai_model or "").strip():
            raise ValueError("BEACON_AI_BASE_URL is set but BEACON_AI_MODEL is not")
        return self

    @model_validator(mode="after")
    def first_token_fits_in_a_turn(self) -> Self:
        if self.ai_first_token_timeout_seconds > self.ai_turn_timeout_seconds:
            raise ValueError(
                "BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS must not exceed "
                "BEACON_AI_TURN_TIMEOUT_SECONDS: the turn would end first"
            )
        return self

    @model_validator(mode="after")
    def phoenix_export_needs_phoenix(self) -> Self:
        if self.phoenix_export_openrouter and self.phoenix_url is None:
            raise ValueError(
                "BEACON_PHOENIX_EXPORT_OPENROUTER is on but BEACON_PHOENIX_URL is not set"
            )
        return self

    @model_validator(mode="after")
    def openrouter_is_all_or_nothing(self) -> Self:
        """Refused at start: half a setup would send text to a third party by
        accident of what was left out (no purposes, a name that is both local and
        remote) or never work (no key)."""
        named = {
            "BEACON_OPENROUTER_API_KEY": self.openrouter_api_key is not None,
            "BEACON_OPENROUTER_MODELS": bool(self.openrouter_models),
            "BEACON_OPENROUTER_PURPOSES": bool(self.openrouter_purposes),
        }
        if not any(named.values()):
            return self
        missing = [name for name, is_set in named.items() if not is_set]
        if missing:
            raise ValueError(
                f"OpenRouter needs its key, models and purposes together; not set: "
                f"{', '.join(missing)}"
            )
        if self.ai_base_url is None:
            raise ValueError(
                "OpenRouter models are offered next to the local ones: "
                "BEACON_AI_BASE_URL and BEACON_AI_MODEL are needed as well"
            )
        try:
            purposes = parse_purposes(self.openrouter_purposes or "")
        except ValueError as exc:
            raise ValueError(f"BEACON_OPENROUTER_PURPOSES: {exc}") from exc
        if CALLER_CHAT not in purposes:
            raise ValueError(
                "BEACON_OPENROUTER_PURPOSES needs beacon.chat: the models are offered in "
                "the chat's model picker"
            )
        remote = set(self.openrouter_model_list)
        for model in sorted(remote):
            if "abliterat" in model.lower():
                raise ValueError(
                    f"BEACON_OPENROUTER_MODELS: {model} is an abliterated model, "
                    "which Beacon is never pointed at (docs/ai.md)"
                )
        both = sorted(remote & set(self.local_model_list))
        if both:
            raise ValueError(
                f"BEACON_OPENROUTER_MODELS: {', '.join(both)} is also a local model; "
                "a model name runs on exactly one endpoint"
            )
        if self.review_brief_enabled and self.review_brief_model in self.local_model_list:
            raise ValueError(
                f"BEACON_REVIEW_BRIEF_MODEL: {self.review_brief_model} is also a local model; "
                "a model name runs on exactly one endpoint"
            )
        # A model that is not allowed for what it is used for would fail on every
        # call (the alert one-liner silently): refused at start instead.
        if self.ai_fast_model in remote and not {CALLER_ALERT, CALLER_SUMMARY} <= purposes:
            raise ValueError(
                "BEACON_AI_FAST_MODEL runs on OpenRouter, so BEACON_OPENROUTER_PURPOSES "
                f"needs {CALLER_ALERT} and {CALLER_SUMMARY}"
            )
        tiers = parse_tier_models(self.ai_tier_models or "")
        if any(model in remote for model in tiers.values()) and CALLER_SPEC not in purposes:
            raise ValueError(
                "BEACON_AI_TIER_MODELS names an OpenRouter model, so "
                f"BEACON_OPENROUTER_PURPOSES needs {CALLER_SPEC}"
            )
        return self

    @model_validator(mode="after")
    def model_notes_are_offered(self) -> Self:
        """Refused at start: a typo would describe a model nobody can pick."""
        try:
            notes = parse_model_notes(self.ai_model_notes or "")
        except ValueError as exc:
            raise ValueError(f"BEACON_AI_MODEL_NOTES: {exc}") from exc
        for model in notes:
            if model not in self.ai_model_list:
                raise ValueError(
                    f"BEACON_AI_MODEL_NOTES: {model} is not one of the offered models "
                    "(BEACON_AI_MODEL, BEACON_AI_MODELS)"
                )
        return self

    @model_validator(mode="after")
    def tier_models_are_offered(self) -> Self:
        """Refused at start: a typo would otherwise suggest a model nobody serves."""
        if self.ai_tier_models is None or not self.ai_tier_models.strip():
            return self
        named = parse_tier_models(self.ai_tier_models)
        offered = {*self.ai_model_list, *([self.ai_fast] if self.ai_fast else [])}
        for tier, model in named.items():
            if model not in offered:
                raise ValueError(
                    f"BEACON_AI_TIER_MODELS: {tier}={model} is not one of the offered models "
                    "(BEACON_AI_MODEL, BEACON_AI_MODELS, BEACON_AI_FAST_MODEL)"
                )
        return self

    @model_validator(mode="after")
    def github_needs_its_app(self) -> Self:
        """Refused at start rather than at the first call: an App needs all three."""
        if self.github_enabled and (
            not (self.github_app_id or "").strip()
            or self.github_private_key_file is None
            or self.github_installation_id is None
        ):
            raise ValueError(
                "BEACON_GITHUB_ENABLED needs BEACON_GITHUB_APP_ID, "
                "BEACON_GITHUB_PRIVATE_KEY_FILE and BEACON_GITHUB_INSTALLATION_ID"
            )
        return self

    @model_validator(mode="after")
    def status_entries_outlive_nothing(self) -> Self:
        # Day partitions are dropped after the retention period: a status
        # entry still visible by its TTL would disappear with them.
        if self.ledger_status_ttl_days > self.ledger_ephemeral_retention_days:
            raise ValueError(
                "BEACON_LEDGER_STATUS_TTL_DAYS must not exceed "
                "BEACON_LEDGER_EPHEMERAL_RETENTION_DAYS"
            )
        return self

    @property
    def ai_enabled(self) -> bool:
        return self.ai_base_url is not None

    @property
    def review_brief_enabled(self) -> bool:
        """OpenRouter may be sent a pull request to write the brief of its review."""
        return CALLER_REVIEW in self.openrouter_purpose_set

    @property
    def openrouter_enabled(self) -> bool:
        """OpenRouter is set up: a key and at least one model. Without both it
        is off and no name resolves to it."""
        return self.openrouter_api_key is not None and bool(self.openrouter_model_list)

    @property
    def openrouter_url(self) -> str:
        return self.openrouter_base_url or "https://openrouter.ai/api/v1"

    @property
    def openrouter_model_list(self) -> list[str]:
        if self.openrouter_api_key is None:
            return []
        names = [m.strip() for m in (self.openrouter_models or "").split(",") if m.strip()]
        return list(dict.fromkeys(names))

    @property
    def openrouter_purpose_set(self) -> frozenset[str]:
        """The purposes OpenRouter may serve (none when it is off)."""
        if not self.openrouter_enabled:
            return frozenset()
        try:
            return parse_purposes(self.openrouter_purposes or "")
        except ValueError:
            return frozenset()

    @property
    def local_model_list(self) -> list[str]:
        """The models of the local endpoint; the default comes first."""
        if self.ai_model is None:
            return []
        extra = [m.strip() for m in (self.ai_models or "").split(",") if m.strip()]
        return list(dict.fromkeys([self.ai_model, *extra]))

    @property
    def ai_model_list(self) -> list[str]:
        """The models a conversation may switch to, both endpoints'; the
        default comes first, the local ones before OpenRouter's."""
        if self.ai_model is None:
            return []
        return list(dict.fromkeys([*self.local_model_list, *self.openrouter_model_list]))

    def endpoint_of(self, model: str) -> EndpointName:
        """Where ``model`` runs: ``openrouter`` if it is one of
        ``BEACON_OPENROUTER_MODELS`` (and OpenRouter is set up) or writes the
        reviews' briefs, else the local endpoint. Exactly one, whatever the
        model's name looks like."""
        writes_briefs = self.review_brief_enabled and model == self.review_brief_model
        return OPENROUTER if writes_briefs or model in self.openrouter_model_list else LOCAL

    def allows(self, model: str, purpose: str) -> bool:
        """``model`` may serve ``purpose``: a local model serves any, an
        OpenRouter one only the purposes of ``BEACON_OPENROUTER_PURPOSES``."""
        return self.endpoint_of(model) != OPENROUTER or purpose in self.openrouter_purpose_set

    def models_for(self, purpose: str) -> list[str]:
        """The models of ``ai_model_list`` that may serve ``purpose``, in its order."""
        return [model for model in self.ai_model_list if self.allows(model, purpose)]

    def context_tokens_for(self, model: str) -> int:
        """The prompt budget of ``model``'s endpoint (``BEACON_AI_CONTEXT_TOKENS``
        or ``BEACON_OPENROUTER_CONTEXT_TOKENS``)."""
        if self.endpoint_of(model) == OPENROUTER:
            return self.openrouter_context_tokens
        return self.ai_context_tokens

    @property
    def ai_fast(self) -> str | None:
        return self.ai_fast_model or self.ai_model

    @property
    def ai_model_descriptions(self) -> dict[str, str | None]:
        """One line about each model of ``ai_model_list``: its note, else what
        its role is (default, fast), else None."""
        notes = parse_model_notes(self.ai_model_notes or "")
        roles = {self.ai_fast: FAST_MODEL_NOTE, self.ai_model: DEFAULT_MODEL_NOTE}
        return {model: notes.get(model) or roles.get(model) for model in self.ai_model_list}

    @property
    def ai_model_endpoints(self) -> dict[str, EndpointName]:
        """Where each model of ``ai_model_list`` runs (``local`` or ``openrouter``)."""
        return {model: self.endpoint_of(model) for model in self.ai_model_list}

    @property
    def ai_tiers(self) -> dict[ModelTier, str | None]:
        """The model of each tier; None where no model is named (all None
        while AI is off)."""
        if self.ai_model is None:
            return dict.fromkeys(MODEL_TIERS)
        tiers: dict[ModelTier, str | None] = {
            "fast": self.ai_fast,
            "standard": self.ai_model,
            "strong": None,
        }
        tiers.update(parse_tier_models(self.ai_tier_models or ""))
        return tiers

    @property
    def kb_enabled(self) -> bool:
        return self.kb_url is not None

    @property
    def phoenix_enabled(self) -> bool:
        return self.phoenix_url is not None

    @property
    def phoenix_export_enabled(self) -> bool:
        """Beacon's OpenRouter calls go to Phoenix as spans."""
        return self.phoenix_export_openrouter and self.phoenix_enabled and self.openrouter_enabled

    @property
    def kb_writes_enabled(self) -> bool:
        # Writing needs reading too: the guard reads before it writes.
        return self.kb_url is not None and self.kb_write_url is not None

    @property
    def stale_after(self) -> timedelta:
        return timedelta(seconds=self.stale_after_seconds)


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, built on first use.

    Cached so the environment is parsed once. Tests do not use this: they
    build their own ``Settings(...)`` and pass it to ``create_app``.
    """
    return Settings()
