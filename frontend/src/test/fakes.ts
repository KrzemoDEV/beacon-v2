import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createElement } from "react";
import { createMemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { vi } from "vitest";
import type {
  AgentAction,
  Assignment,
  Health,
  MachineSummary,
  Project,
  PullSummary,
  SessionSummary,
  SessionMessage,
  RelatedTask,
  RelatedTasks,
  TaskDetail,
} from "../api/client";
import type { LedgerEntry } from "../api/ledger";
import type { ActionPolicy, AiStatus } from "../api/chat";
import type { KbStatus, KnowledgeInventory, MemoryChunk } from "../api/kb";
import type { AuditCounts, AuditRow } from "../api/audit";
import type { LlmCall, LlmCallDetail, LlmStatus, LlmSummary } from "../api/llm";
import { preloadPages } from "../lazyPage";
import { panelRoutes } from "../routes";

// The panel's heavy pages are chunks loaded when first opened. A test renders a route and looks at
// once, so load them all before any test runs: a route then draws without suspending, as it did
// before the split.
await preloadPages();

/** Stand-in for the browser's EventSource, which jsdom does not provide. */
export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  // The readyState constants of the real class: the panel compares with `EventSource.CLOSED`.
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  onerror: (() => void) | null = null;
  closed = false;
  /** 2 (CLOSED) after `fail(true)`: the browser gave up, as it does on an HTTP error answer. */
  readyState = 0;
  private listeners = new Map<string, ((event: MessageEvent<string>) => void)[]>();

  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, listener: (event: MessageEvent<string>) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  close() {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }
  /**
   * The connection failed. A network drop leaves the browser retrying (`gaveUp` false); an HTTP error
   * answer (a proxy's 502 while the server restarts) closes the stream for good.
   */
  fail(gaveUp = false) {
    this.readyState = gaveUp ? FakeEventSource.CLOSED : FakeEventSource.CONNECTING;
    this.onerror?.();
  }
  /** Deliver a server-sent event to the listeners. */
  emit(type: string, data: unknown) {
    const event = new MessageEvent(type, { data: JSON.stringify(data) });
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
  static latest(): FakeEventSource {
    const latest = FakeEventSource.instances.at(-1);
    if (!latest) throw new Error("no EventSource was opened");
    return latest;
  }
}

type Handler = (init?: RequestInit) => Response | Promise<Response>;

/** Stub fetch with one handler per "METHOD /path". Unknown routes are 404. */
export function routeFetch(routes: Record<string, Handler>) {
  const fetchMock = vi.fn((input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    const handler = routes[key];
    return Promise.resolve(handler ? handler(init) : json(404, { detail: `no route ${key}` }));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), { status });
}

export function session(overrides: Partial<SessionSummary> = {}): SessionSummary {
  return {
    session_id: "s1",
    machine: "mac-mini",
    tool: "claude-code",
    project: "beacon",
    cwd: "/home/dev/beacon",
    status: "working",
    last_message: "running the tests",
    last_turn_kind: null,
    last_turn_message: null,
    last_turn_at: null,
    first_seen_at: "2026-11-21T12:00:00Z",
    last_event_at: "2026-11-21T12:00:00Z",
    last_event_received_at: "2026-11-21T12:00:00Z",
    project_id: "p1",
    git_remote: null,
    git_branch: null,
    git_head: null,
    acked_at: null,
    stale: false,
    alerting: false,
    started_by_beacon: false,
    waiting_for: null,
    can_reply: true,
    reply_blocked: null,
    archived_at: null,
    archived_by: null,
    ...overrides,
  };
}

/**
 * Render the panel (layout and routes) at `path`, with a fresh query cache
 * (no retries, so a failing request fails at once) and an in-memory router.
 */
export function renderWithProviders(
  path: string,
  { onLoggedOut = () => {} }: { onLoggedOut?: () => void } = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(panelRoutes(onLoggedOut), {
    initialEntries: [path],
  });
  const view = render(
    createElement(
      QueryClientProvider,
      { client: queryClient },
      createElement(RouterProvider, { router }),
    ),
  );
  return { ...view, queryClient, router };
}

export function task(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    task_id: "t1",
    title: "Fix the flaky test",
    project_id: null,
    machine: null,
    status: "queued",
    priority: 0,
    depends_on: [],
    waiting_for: [],
    attempts: 0,
    max_attempts: 3,
    permitted_tools: null,
    created_at: "2026-11-21T12:00:00Z",
    updated_at: "2026-11-21T12:00:00Z",
    created_by_kind: "human",
    created_by_id: "owner",
    assignment: null,
    criteria: [],
    criteria_owner_checked: 0,
    criteria_total: 0,
    brief: "Find out why test_x fails.",
    acceptance: null,
    result: null,
    result_excerpt: null,
    grants: [],
    repo: null,
    base_branch: null,
    work_branch: null,
    pull_id: null,
    pr_number: null,
    pr_url: null,
    pr_state: null,
    pr_head_sha: null,
    spec: null,
    spec_complexity: null,
    spec_regeneration: null,
    spec_status: null,
    pending_start: null,
    last_start: null,
    ...overrides,
  };
}

/** What `GET /api/tasks/{id}/related` answers for a task nothing is linked to. */
export function related(overrides: Partial<RelatedTasks> = {}): RelatedTasks {
  return { before: [], after: [], filed_from: null, filed: [], truncated: false, ...overrides };
}

export function relatedTask(overrides: Partial<RelatedTask> = {}): RelatedTask {
  return { task_id: "r1", title: "Linked task", status: "queued", created_at: "2026-11-21T12:00:00Z", through: null, ...overrides };
}

/** A pull request without a task, as a review page (`pr`) or the list carries it. */
export function pull(overrides: Partial<PullSummary> = {}): PullSummary {
  return {
    pull_id: "p7",
    repo: "github.com/example/demo",
    number: 7,
    project_id: null,
    title: "Handle an empty cart",
    author: "octocat",
    url: "https://github.com/example/demo/pull/7",
    state: "open",
    draft: false,
    from_fork: false,
    base_branch: "main",
    head_branch: "fix/empty-cart",
    head_sha: "abcdef1234567",
    created_at: "2026-11-20T12:00:00Z",
    updated_at: "2026-11-21T12:00:00Z",
    merged_at: null,
    task_id: null,
    readable: true,
    review: null,
    reviewed: null,
    ci: null,
    ...overrides,
  };
}

export function lease(overrides: Partial<Assignment> = {}): Assignment {
  return {
    assignment_id: "a1",
    task_id: "t1",
    session_id: "s1",
    machine: "mac-mini",
    claimed_at: "2026-11-21T12:00:00Z",
    delivered_at: null,
    released_at: null,
    outcome: null,
    lease_expires_at: "2026-11-21T12:15:00Z",
    brief_pending: true,
    spec_sent: null,
    ...overrides,
  };
}

export function machine(overrides: Partial<MachineSummary> = {}): MachineSummary {
  return {
    machine_id: "m1",
    name: "studio",
    hostname: "studio.local",
    arch: null,
    os: null,
    enrolled_at: "2026-11-21T10:00:00Z",
    last_seen_at: null,
    revoked_at: null,
    agent: { enabled: false, available: true, state: "not_installed" },
    sessions: { by_status: { idle: 0, working: 0, ready: 0, waiting: 0, error: 0, done: 0 }, live: 0, stale: 0 },
    tools: [],
    ...overrides,
  };
}

/** A row of GET /api/machines/{id}/agent/actions: a start that worked. */
export function agentAction(overrides: Partial<AgentAction> = {}): AgentAction {
  return {
    action_id: "a1",
    kind: "start_session",
    state: "succeeded",
    actor_kind: "human",
    actor_id: "panel",
    session_id: null,
    proposal_id: null,
    params: {},
    created_at: "2026-11-21T12:00:00Z",
    sent_at: "2026-11-21T12:00:01Z",
    finished_at: "2026-11-21T12:00:02Z",
    expires_at: "2026-11-21T12:01:00Z",
    result: null,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

/** GET /api/health of a healthy backend whose worker was never seen. */
export function health(overrides: Partial<Health> = {}): Health {
  return {
    status: "ok",
    database: "ok",
    version: "2.0.0.dev0",
    worker_seen_at: null,
    stale_after_seconds: 900,
    ...overrides,
  };
}

export function project(overrides: Partial<Project> = {}): Project {
  return {
    project_id: "p1",
    slug: "demo",
    name: "Demo",
    kb_path: null,
    created_at: "2026-11-21T12:00:00Z",
    archived_at: null,
    stale_after_seconds: null,
    review_guidelines: null,
    repos: [],
    session_count: 0,
    sessions_by_status: { idle: 0, working: 0, ready: 0, waiting: 0, error: 0, done: 0 },
    kb_shared: 0,
    oldest_pending_at: null,
    open_tasks: 0,
    pending_proposals: 0,
    ...overrides,
  };
}

export function ledgerEntry(overrides: Partial<LedgerEntry> = {}): LedgerEntry {
  return {
    specversion: "1.0",
    id: "01JAAAAAAAAAAAAAAAAAAAAAAA",
    seq: 1,
    project: "demo",
    type: "finding",
    subject: null,
    status: null,
    summary: "The cache key ignores the locale",
    body: [],
    supersedes: [],
    refs: [],
    derived_from: [],
    answered_by_seqs: [],
    decided_by_seq: null,
    retracted_by_seq: null,
    answers: null,
    covers_until_seq: null,
    confidence: null,
    valid_from: null,
    valid_until: null,
    git: null,
    visibility: "shared",
    source: "beacon://machines/m1/sessions/s1",
    provenance: {
      actor_kind: "session",
      machine: "mac-mini",
      machine_id: "m1",
      agent: "claude-code",
      model: null,
      session: "s1",
      trust: "agent",
      time: "2026-11-21T12:00:00Z",
    },
    expires_at: null,
    retracted: false,
    quarantined: false,
    quarantined_reason: null,
    quarantined_at: null,
    quarantined_by: null,
    ...overrides,
  };
}

/** GET /api/llm/status of a reachable Phoenix project. */
export function llmStatus(overrides: Partial<LlmStatus> = {}): LlmStatus {
  return {
    configured: true,
    reachable: true,
    detail: null,
    project: "beacon-demo",
    browse_url: null,
    checked_at: null,
    ...overrides,
  };
}

/** GET /api/kb/status of a link that polls fine. */
export function kbStatus(overrides: Partial<KbStatus> = {}): KbStatus {
  return {
    enabled: true,
    adapter: "silverbullet",
    browse_url: null,
    writes_enabled: true,
    search_enabled: true,
    last_poll_at: "2026-11-21T12:00:00Z",
    last_ok_at: "2026-11-21T12:00:00Z",
    last_error: null,
    pages_total: 418,
    pages_indexed: 412,
    ...overrides,
  };
}

/** GET /api/ai/status of a reachable endpoint. */
export function aiStatus(overrides: Partial<AiStatus> = {}): AiStatus {
  return {
    configured: true,
    reachable: true,
    detail: null,
    default_model: "orchestrator",
    fast_model: "orchestrator-fast",
    embed_model: "embed-small",
    embed_backlog: 0,
    models: ["orchestrator", "orchestrator-fast"],
    // The spec panel's list follows `models` unless a test narrows it.
    spec_models: overrides.models ?? ["orchestrator", "orchestrator-fast"],
    adr_models: overrides.models ?? ["orchestrator", "orchestrator-fast"],
    model_descriptions: { orchestrator: "The default: answers every conversation that picks no other model" },
    model_endpoints: { orchestrator: "local", "orchestrator-fast": "local" },
    endpoints: [],
    checked_at: null,
    ...overrides,
  };
}

/** One row of GET /api/settings/action-policies: a bookkeeping action on its default. */
export function actionPolicy(overrides: Partial<ActionPolicy> = {}): ActionPolicy {
  return {
    action: "ack_session",
    description: "Acknowledge a session's alert.",
    policy: "confirm",
    is_default: true,
    hard_floor: false,
    allowed: ["auto", "confirm", "deny"],
    updated_at: null,
    updated_by: null,
    ...overrides,
  };
}

export function llmCall(overrides: Partial<LlmCall> = {}): LlmCall {
  return {
    span_id: "00f067aa0ba902b7",
    trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
    started_at: "2026-11-21T12:00:00Z",
    duration_ms: 1234,
    model: "orchestrator",
    upstream_model: "provider/model-large",
    status: "ok",
    finish_reason: "stop",
    prompt_tokens: 1200,
    completion_tokens: 85,
    total_tokens: 1285,
    cost_usd: null,
    caller: "beacon.chat",
    route: "/v1/chat/completions",
    content_captured: true,
    url: null,
    ...overrides,
  };
}

export function llmCallDetail(overrides: Partial<LlmCallDetail> = {}): LlmCallDetail {
  return {
    ...llmCall(),
    input: [{ role: "user", text: "Say hello", truncated: false }],
    output: [{ role: "assistant", text: "Hello!", truncated: false }],
    ...overrides,
  };
}

/** GET /api/llm/summary of a window with a few calls of one model. */
export function llmSummary(overrides: Partial<LlmSummary> = {}): LlmSummary {
  return {
    calls: { total: 214, ok: 196, error: 11, unknown: 7 },
    complete: true,
    computed_at: "2026-11-21T12:00:00Z",
    since: "2026-11-20T12:00:00Z",
    until: "2026-11-21T12:00:00Z",
    errors_by_model: [
      { model: "reviewer", calls: 60, errors: 6 },
      { model: "orchestrator", calls: 140, errors: 5 },
    ],
    tokens: {
      total: 1_840_000,
      prompt: 1_710_000,
      completion: 128_000,
      calls_without_counts: 0,
      largest: { span_id: "00f067aa0ba902b7", total_tokens: 41_200 },
    },
    duration: {
      p50_ms: 2300,
      p95_ms: 18_400,
      by_model: [
        { model: "orchestrator", calls: 140, p50_ms: 2200, p95_ms: 4100 },
        { model: "reviewer", calls: 60, p50_ms: 12_400, p95_ms: 29_800 },
      ],
    },
    ...overrides,
  };
}

/** One row of GET /api/audit: an owner's routine, successful change. */
export function auditRow(overrides: Partial<AuditRow> = {}): AuditRow {
  return {
    id: 1,
    at: "2026-11-21T12:00:00Z",
    actor_kind: "human",
    actor_id: "owner",
    action: "task.create",
    target: "t-1049",
    payload_digest: "sha256:9f2c4b7e01d3",
    detail: null,
    outcome: "ok",
    ...overrides,
  };
}

/** GET /api/audit/counts: every stored word is a key, zero when there is none. */
export function auditCounts(overrides: Partial<AuditCounts> = {}): AuditCounts {
  return {
    total: 0,
    by_outcome: { ok: 0, error: 0, denied: 0, refused: 0 },
    by_actor_kind: {
      human: 0,
      machine: 0,
      session: 0,
      orchestrator: 0,
      kb: 0,
      policy: 0,
      agent_conn: 0,
      system: 0,
    },
    ...overrides,
  };
}

export function sessionMessage(overrides: Partial<SessionMessage> = {}): SessionMessage {
  return {
    message_id: "m1",
    session_id: "s1",
    text: "Use the staging database.",
    answers: null,
    status: "pending",
    created_at: "2026-11-21T12:00:00Z",
    delivered_at: null,
    expires_at: "2026-11-21T13:00:00Z",
    created_by: "owner",
    ...overrides,
  };
}

/** A project with nothing kept yet (every count zero, embeddings on). */
export function knowledgeInventory(
  overrides: Partial<KnowledgeInventory> = {},
): KnowledgeInventory {
  return {
    embedding_enabled: true,
    sessions: { total: 0, last_seen_at: null },
    tasks: { by_status: {} },
    ledger: { by_visibility: {}, retracted: 0 },
    kb_pages: { shared: 0, not_shared: 0 },
    memory: [],
    memory_without_project: 0,
    ...overrides,
  };
}

export function memoryChunk(overrides: Partial<MemoryChunk> = {}): MemoryChunk {
  return {
    id: 30,
    kind: "transcript_window",
    source_id: "ev-1",
    chunk_no: 0,
    session_id: "s1",
    visibility: null,
    source_at: "2026-11-28T11:00:00Z",
    embedded: true,
    preview: "ran the migrations",
    excluded: [],
    quarantined_reason: null,
    quarantined_at: null,
    quarantined_by: null,
    ...overrides,
  };
}
