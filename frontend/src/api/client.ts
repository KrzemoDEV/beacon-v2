import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type SessionSummary = components["schemas"]["SessionSummary"];
export type SessionDetail = components["schemas"]["SessionDetail"];
export type OpenQuestion = components["schemas"]["OpenQuestion"];
export type SessionEvent = components["schemas"]["EventSummary"];
export type SessionStatus = SessionSummary["status"];
export type SessionMessage = components["schemas"]["SessionMessage"];
export type Answer = components["schemas"]["Answer"];
export type MessageStatus = components["schemas"]["MessageStatus"];
export type AuthState = components["schemas"]["AuthState"];
export type MachineSummary = components["schemas"]["MachineSummary"];
export type EnrollmentCreated = components["schemas"]["EnrollmentCreated"];
export type EnrollmentStatus = components["schemas"]["EnrollmentStatus"];
export type Project = components["schemas"]["ProjectOut"];
export type StartSession = components["schemas"]["StartSessionIn"];
export type AgentAction = components["schemas"]["AgentActionOut"];
export type UnassignedRepo = components["schemas"]["UnassignedRepo"];
export type ProjectCreate = components["schemas"]["ProjectCreate"];
export type TaskSummary = components["schemas"]["TaskSummary"];
export type TaskDetail = components["schemas"]["TaskDetail"];
export type RelatedTasks = components["schemas"]["RelatedTasksOut"];
export type RelatedTask = components["schemas"]["RelatedTaskOut"];
export type TaskStatus = components["schemas"]["TaskStatus"];
export type TaskCounts = components["schemas"]["TaskCounts"];
export type TaskSpec = components["schemas"]["TaskSpec"];
export type TaskPatch = components["schemas"]["TaskPatch"];
export type Assignment = components["schemas"]["AssignmentOut"];
export type TaskStart = components["schemas"]["TaskStartOut"];
export type StartTaskSession = components["schemas"]["StartSessionRequest"];
export type TaskSessionStarted = components["schemas"]["StartSessionOut"];
export type Grant = components["schemas"]["GrantOut"];
export type PullRequest = components["schemas"]["PullOut"];
export type PullSummary = components["schemas"]["PullSummary"];
export type PullState = components["schemas"]["PrState"];
export type PullList = components["schemas"]["PullsOut"];
export type ReviewPage = components["schemas"]["ReviewPageOut"];
export type Ci = components["schemas"]["CiOut"];
export type CiState = components["schemas"]["CiState"];
export type CheckState = components["schemas"]["CheckState"];
export type ReviewFile = components["schemas"]["FileOut"];
export type ReviewComment = components["schemas"]["CommentOut"];
export type CodeReview = components["schemas"]["ReviewOut"];
export type ReviewRun = components["schemas"]["RunOut"];
export type ReviewFinding = components["schemas"]["FindingOut"];
export type ReviewKind = components["schemas"]["ReviewKind"];
export type ReviewEvent = components["schemas"]["ReviewEvent"];
export type ReviewActivity = components["schemas"]["ActivityOut"];
export type Criterion = components["schemas"]["CriterionOut"];
export type CriterionCheck = components["schemas"]["CriterionCheck"];
export type CommentSide = components["schemas"]["CommentSide"];
export type DraftIn = components["schemas"]["DraftIn"];
export type SubmitIn = components["schemas"]["SubmitIn"];
export type MergeIn = components["schemas"]["MergeIn"];
export type ConsultIn = components["schemas"]["ConsultIn"];
export type ConsultOut = components["schemas"]["ConsultOut"];
export type Health = components["schemas"]["HealthResponse"];

/** How long a request may take before the panel gives up on it. */
export const REQUEST_TIMEOUT_MS = 30_000;

/** What an `ApiError` knows besides the status and the message. */
type ApiErrorDetails = {
  /** The server's machine-readable reason (`{"detail": ..., "code": ...}`), when it sent one. */
  code?: string | null;
  /** Seconds to wait before trying again, from the `Retry-After` header. */
  retryAfter?: number | null;
  method?: string;
  path?: string;
  statusText?: string;
};

/**
 * A request that failed: the server answered with an error status (`status` is
 * that status) or did not answer in time (`status` 0, `code` "timeout").
 * `message` is the server's `detail`, which is meant to be shown as it is.
 */
export class ApiError extends Error {
  readonly code: string | null;
  readonly retryAfter: number | null;
  readonly method: string;
  readonly path: string;
  readonly statusText: string;

  constructor(
    readonly status: number,
    message: string,
    { code = null, retryAfter = null, method = "", path = "", statusText = "" }: ApiErrorDetails = {},
  ) {
    super(message);
    this.code = code;
    this.retryAfter = retryAfter;
    this.method = method;
    this.path = path;
    this.statusText = statusText;
  }
}

/** The `ApiError` for a response that is not ok: FastAPI's `detail`, the status line as a fallback. */
export async function apiErrorFrom(response: Response, method: string, path: string): Promise<ApiError> {
  let detail = `HTTP ${response.status}`;
  let code: string | null = null;
  try {
    const body = (await response.json()) as { detail?: unknown; code?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
    if (typeof body.code === "string") code = body.code;
  } catch {
    // not JSON: keep the status line
  }
  // Seconds only: the HTTP-date form of the header is not something the server sends.
  const wait = response.headers.get("Retry-After");
  const retryAfter = wait !== null && /^\d+$/.test(wait.trim()) ? Number(wait) : null;
  return new ApiError(response.status, detail, {
    code,
    retryAfter,
    method,
    path,
    statusText: response.statusText,
  });
}

/** The board's date window on when tasks were created: ISO instants, either end optional. */
export type CreatedWindow = { created_from?: string; created_to?: string };

/** Which pull requests a list holds: one state, of every project, one project, or (`null`) of none. */
export type PullsFilter = { state: PullState; projectId?: string | null };

/** The window as a query string (with its "?"), or "" for none. */
function createdQuery(window: CreatedWindow): string {
  const query = new URLSearchParams();
  if (window.created_from) query.set("created_from", window.created_from);
  if (window.created_to) query.set("created_to", window.created_to);
  const text = query.toString();
  return text ? `?${text}` : "";
}

/** What `request` takes besides a `fetch` init: how long to wait for this one call. */
export type RequestOptions = RequestInit & { timeoutMs?: number };

export async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  return call(path, init, async (response) => {
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  });
}

/**
 * An abort signal that fires after `ms` (reason: a `TimeoutError`) or when `outer`, the
 * caller's own signal (a cancelled query), does. `clear` stops the timer once the call is over.
 * Written out instead of `AbortSignal.timeout` + `AbortSignal.any`, which older iOS lacks.
 */
function timeoutSignal(ms: number, outer?: AbortSignal | null): { signal: AbortSignal; clear: () => void } {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new DOMException("The request timed out.", "TimeoutError")), ms);
  if (outer?.aborted) controller.abort(outer.reason);
  else outer?.addEventListener("abort", () => controller.abort(outer.reason), { once: true });
  return { signal: controller.signal, clear: () => clearTimeout(timer) };
}

/**
 * The one place a request is made: the timeout covers the wait for the answer *and* the
 * reading of its body, and every outcome that is not a success is an `ApiError`, except
 * the caller's own abort and a network failure (a `TypeError` from `fetch`).
 */
async function call<T>(
  path: string,
  { timeoutMs = REQUEST_TIMEOUT_MS, ...init }: RequestOptions = {},
  read: (response: Response) => Promise<T>,
): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const guard = timeoutSignal(timeoutMs, init.signal);
  try {
    const response = await fetch(path, {
      ...init,
      signal: guard.signal,
      headers: { "Content-Type": "application/json", ...init.headers },
    });
    if (!response.ok) throw await apiErrorFrom(response, method, path);
    return await read(response);
  } catch (error) {
    // A timeout is the one abort the caller did not ask for: say so in words.
    if (error instanceof DOMException && error.name === "TimeoutError") throw timeoutError(method, path);
    throw error;
  } finally {
    guard.clear();
  }
}

/**
 * A change (POST, PATCH, ...) may have been applied although its answer never came: the
 * message says so, so nobody submits it twice on a guess. A read can simply be repeated.
 */
function timeoutError(method: string, path: string): ApiError {
  const message =
    method === "GET" || method === "HEAD"
      ? "The server did not answer in time. Check the connection and try again."
      : "The server did not answer in time. The change may have gone through: check before trying again.";
  return new ApiError(0, message, { code: "timeout", method, path });
}

/**
 * Whether TanStack Query tries a failed read again (it never retries a write): a network
 * failure or a timeout, twice at most. An answer with an error status is the server's
 * decision, and asking again does not change it.
 */
export function retryRead(failureCount: number, error: unknown): boolean {
  const transient = !(error instanceof ApiError) || error.status === 0;
  return transient && failureCount < 2;
}

export const api = {
  // A 503 (database unreachable) arrives as an ApiError like any other failure.
  health: () => request<Health>("/api/health"),
  me: () => request<AuthState>("/api/auth/me"),
  login: (password: string) =>
    request<void>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  sessions: () => request<SessionSummary[]>("/api/sessions"),
  session: (sessionId: string) =>
    request<SessionDetail>(`/api/sessions/${encodeURIComponent(sessionId)}`),
  projectSessions: (slug: string) =>
    request<SessionSummary[]>(`/api/sessions?project=${encodeURIComponent(slug)}`),
  // `seen` is the last_event_received_at the panel displayed: the server
  // silences only events up to it, never one that arrived meanwhile.
  ack: (sessionId: string, seen: string) =>
    request<SessionSummary>(`/api/sessions/${encodeURIComponent(sessionId)}/ack`, {
      method: "POST",
      body: JSON.stringify({ seen_event_received_at: seen }),
    }),
  // A reply from the operator to a session; it reaches the session with a later hook.
  sessionMessages: (sessionId: string) =>
    request<SessionMessage[]>(`/api/sessions/${encodeURIComponent(sessionId)}/messages`),
  sendSessionMessage: (sessionId: string, text: string) =>
    request<SessionMessage>(`/api/sessions/${encodeURIComponent(sessionId)}/messages`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  cancelSessionMessage: (sessionId: string, messageId: string) =>
    request<SessionMessage>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/cancel`,
      { method: "POST" },
    ),
  machines: () => request<MachineSummary[]>("/api/machines"),
  // `baseUrl` is only sent when the user typed one; the server then builds the command for it.
  enroll: (baseUrl?: string) =>
    request<EnrollmentCreated>("/api/enrollments", {
      method: "POST",
      body: JSON.stringify(baseUrl ? { base_url: baseUrl } : {}),
    }),
  // Where an enrollment stands: not used, used (the machine exists), or its machine has reported.
  enrollment: (enrollmentId: string) =>
    request<EnrollmentStatus>(`/api/enrollments/${encodeURIComponent(enrollmentId)}`),
  // Let Beacon start (or stop starting) sessions on a machine. Idempotent.
  setAgentEnabled: (machineId: string, enabled: boolean) =>
    request<MachineSummary>(`/api/machines/${encodeURIComponent(machineId)}/agent`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  // What Beacon asked the machine's agent to do: the latest 20, newest first.
  agentActions: (machineId: string) =>
    request<AgentAction[]>(`/api/machines/${encodeURIComponent(machineId)}/agent/actions`),
  revoke: (machineId: string) =>
    request<MachineSummary>(`/api/machines/${encodeURIComponent(machineId)}/revoke`, {
      method: "POST",
    }),
  projects: () => request<Project[]>("/api/projects"),
  project: (slug: string) => request<Project>(`/api/projects/${encodeURIComponent(slug)}`),
  createProject: (body: ProjectCreate) =>
    request<Project>("/api/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Only the fields present change; `kb_path: null` clears the path.
  updateProject: (slug: string, body: components["schemas"]["ProjectPatch"]) =>
    request<Project>(`/api/projects/${encodeURIComponent(slug)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  // Queue a new session of the project on a machine, through its agent. The folder is the server's choice.
  startProjectSession: (slug: string, body: StartSession) =>
    request<AgentAction>(`/api/projects/${encodeURIComponent(slug)}/sessions`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  archiveProject: (slug: string) =>
    request<Project>(`/api/projects/${encodeURIComponent(slug)}/archive`, {
      method: "POST",
    }),
  unarchiveProject: (slug: string) =>
    request<Project>(`/api/projects/${encodeURIComponent(slug)}/unarchive`, {
      method: "POST",
    }),
  deleteProject: (slug: string) =>
    request<void>(`/api/projects/${encodeURIComponent(slug)}?confirm=${encodeURIComponent(slug)}`, {
      method: "DELETE",
    }),
  addRepo: (slug: string, remoteUrl: string) =>
    request<Project>(`/api/projects/${encodeURIComponent(slug)}/repos`, {
      method: "POST",
      body: JSON.stringify({ remote_url: remoteUrl }),
    }),
  removeRepo: (slug: string, remote: string) =>
    request<Project>(
      `/api/projects/${encodeURIComponent(slug)}/repos?remote=${encodeURIComponent(remote)}`,
      { method: "DELETE" },
    ),
  unassignedRepos: () => request<UnassignedRepo[]>("/api/repos/unassigned"),
  // The window is optional: the tasks created from `created_from` (inclusive) to `created_to` (exclusive).
  taskCounts: (window: CreatedWindow = {}) => request<TaskCounts>(`/api/tasks/counts${createdQuery(window)}`),
  tasks: (window: CreatedWindow = {}) => request<TaskSummary[]>(`/api/tasks${createdQuery(window)}`),
  task: (taskId: string) => request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}`),
  taskAssignments: (taskId: string) =>
    request<Assignment[]>(`/api/tasks/${encodeURIComponent(taskId)}/assignments`),
  relatedTasks: (taskId: string) =>
    request<RelatedTasks>(`/api/tasks/${encodeURIComponent(taskId)}/related`),
  createTask: (body: TaskSpec) =>
    request<TaskDetail>("/api/tasks", { method: "POST", body: JSON.stringify(body) }),
  // Only the fields present change; `null` clears an optional one.
  updateTask: (taskId: string, body: TaskPatch) =>
    request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  setTaskStatus: (taskId: string, status: TaskStatus, result?: string) =>
    request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}/status`, {
      method: "POST",
      body: JSON.stringify(result === undefined ? { status } : { status, result }),
    }),
  assignTask: (taskId: string, sessionId: string) =>
    request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}/assign`, {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId }),
    }),
  /** Machines where Beacon knows a folder of the task's project (and that fit its pin). */
  taskStartMachines: (taskId: string) =>
    request<string[]>(`/api/tasks/${encodeURIComponent(taskId)}/start-machines`),
  startTaskSession: (taskId: string, body: StartTaskSession) =>
    request<TaskSessionStarted>(`/api/tasks/${encodeURIComponent(taskId)}/start-session`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  releaseTask: (taskId: string) =>
    request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}/release`, { method: "POST" }),
  deleteTask: (taskId: string) => request<void>(`/api/tasks/${encodeURIComponent(taskId)}`, { method: "DELETE" }),
  grantTool: (taskId: string, tool: string) =>
    request<Grant>(`/api/tasks/${encodeURIComponent(taskId)}/grants`, {
      method: "POST",
      body: JSON.stringify({ tool }),
    }),
  revokeGrant: (taskId: string, grantId: string) =>
    request<void>(
      `/api/tasks/${encodeURIComponent(taskId)}/grants/${encodeURIComponent(grantId)}`,
      { method: "DELETE" },
    ),
  // Beacon's own database: the worker keeps the list current.
  pulls: ({ state, projectId }: PullsFilter) => {
    const query = new URLSearchParams({ state });
    if (projectId === null) query.set("no_project", "true");
    else if (projectId !== undefined) query.set("project_id", projectId);
    return request<PullList>(`/api/pulls?${query.toString()}`);
  },
  // The pull request's files and diff are read from GitHub on every call.
  review: (pullId: string) => request<ReviewPage>(`/api/pulls/${encodeURIComponent(pullId)}/review`),
  // Comments, reviews, runs and findings from Beacon's own database only (no GitHub call): cheap to poll.
  reviewActivity: (pullId: string) =>
    request<ReviewActivity>(`/api/pulls/${encodeURIComponent(pullId)}/review/activity`),
  // The owner checks (or unchecks) acceptance criterion `n`; 409 `criteria_changed` when its text moved on.
  checkCriterion: (taskId: string, n: number, body: CriterionCheck) =>
    request<TaskDetail>(`/api/tasks/${encodeURIComponent(taskId)}/criteria/${n}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  addComment: (pullId: string, body: DraftIn) =>
    request<ReviewComment>(`/api/pulls/${encodeURIComponent(pullId)}/review/comments`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  editComment: (pullId: string, commentId: string, body: string) =>
    request<ReviewComment>(
      `/api/pulls/${encodeURIComponent(pullId)}/review/comments/${encodeURIComponent(commentId)}`,
      { method: "PATCH", body: JSON.stringify({ body }) },
    ),
  discardComment: (pullId: string, commentId: string) =>
    request<void>(
      `/api/pulls/${encodeURIComponent(pullId)}/review/comments/${encodeURIComponent(commentId)}`,
      { method: "DELETE" },
    ),
  submitReview: (pullId: string, body: SubmitIn) =>
    request<CodeReview>(`/api/pulls/${encodeURIComponent(pullId)}/review/submit`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  mergePull: (pullId: string, body: MergeIn) =>
    request<void>(`/api/pulls/${encodeURIComponent(pullId)}/review/merge`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  consult: (pullId: string, body: ConsultIn) =>
    request<ConsultOut>(`/api/pulls/${encodeURIComponent(pullId)}/review/consult`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  startReview: (pullId: string, kind: ReviewKind) =>
    request<ReviewRun[]>(`/api/pulls/${encodeURIComponent(pullId)}/review/runs`, {
      method: "POST",
      body: JSON.stringify({ kind }),
    }),
  dismissFinding: (pullId: string, findingId: string, reason: string) =>
    request<ReviewFinding>(
      `/api/pulls/${encodeURIComponent(pullId)}/review/findings/${encodeURIComponent(findingId)}/dismiss`,
      { method: "POST", body: JSON.stringify({ reason }) },
    ),
  reopenFinding: (pullId: string, findingId: string) =>
    request<ReviewFinding>(
      `/api/pulls/${encodeURIComponent(pullId)}/review/findings/${encodeURIComponent(findingId)}/reopen`,
      { method: "POST" },
    ),
};
