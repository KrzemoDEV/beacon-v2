import { keepPreviousData, useIsMutating, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  ApiError,
  api,
  type Assignment,
  type CreatedWindow,
  type RelatedTasks,
  type SessionSummary,
  type TaskCounts,
  type TaskStatus,
  type TaskSummary,
} from "./api/client";
import type { StatusTone } from "./components/ui/tones";

// ["tasks"] is the board; ["tasks", id] one task and ["tasks", id,
// "assignments"] its history. Invalidating ["tasks"] (what a `task` frame
// from the stream does) refreshes all of them at once.
export const tasksKey = ["tasks"] as const;
export const taskKey = (taskId: string) => ["tasks", taskId] as const;
export const taskAssignmentsKey = (taskId: string) => ["tasks", taskId, "assignments"] as const;

export const relatedTasksKey = (taskId: string) => ["tasks", taskId, "related"] as const;

// The true totals per status (the sidebar's "open tasks" badge). Under ["tasks"], so a `task` frame
// refreshes it with everything else.
export const taskCountsKey = ["tasks", "counts"] as const;

// Lease expiries and grant countdowns move with nothing happening, so the
// board is also re-read on an interval, like the sessions list.
const REFRESH_MS = 30_000;

const isWindowed = (window: CreatedWindow) => Boolean(window.created_from || window.created_to);

/** The board of a date window: its own cache entry, under ["tasks"] like the rest; no window is the plain board. */
export const windowedTasksKey = (window: CreatedWindow = {}) =>
  isWindowed(window) ? ([...tasksKey, window] as const) : tasksKey;
export const windowedCountsKey = (window: CreatedWindow = {}) =>
  isWindowed(window) ? ([...taskCountsKey, window] as const) : taskCountsKey;

export function useTasks(window: CreatedWindow = {}) {
  return useQuery({
    queryKey: windowedTasksKey(window),
    queryFn: () => api.tasks(window),
    // A new window keeps the board on screen until its answer comes.
    placeholderData: keepPreviousData,
    refetchInterval: REFRESH_MS,
  });
}

export function useTaskCounts(window: CreatedWindow = {}) {
  return useQuery({
    queryKey: windowedCountsKey(window),
    queryFn: () => api.taskCounts(window),
    placeholderData: keepPreviousData,
    refetchInterval: REFRESH_MS,
  });
}

/** Tasks that are not finished: everything except done, cancelled and failed. */
export function openTaskCount(byStatus: TaskCounts["by_status"]): number {
  const { queued, assigned, in_progress, blocked, review } = byStatus;
  return queued + assigned + in_progress + blocked + review;
}

/** One task; nothing is read for `null` (a pull request without a task). */
export function useTask(taskId: string | null) {
  return useQuery({ queryKey: taskKey(taskId ?? ""), queryFn: () => api.task(taskId ?? ""), enabled: taskId !== null });
}

export function useTaskAssignments(taskId: string) {
  return useQuery({
    queryKey: taskAssignmentsKey(taskId),
    queryFn: () => api.taskAssignments(taskId),
  });
}

/** The tasks linked to one (what comes before and after it, what was filed from it); nothing is read for `null`. */
export function useRelatedTasks(taskId: string | null) {
  return useQuery({
    queryKey: relatedTasksKey(taskId ?? ""),
    queryFn: () => api.relatedTasks(taskId ?? ""),
    enabled: taskId !== null,
  });
}

/** After any task write: the board, every open task and the audit log. */
export function useRefreshTasks() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: tasksKey }),
      queryClient.invalidateQueries({ queryKey: ["audit"] }),
    ]);
}

// The mutation that deletes a task, so its own page can tell that a 404 is the delete at work.
export const deleteTaskKey = (taskId: string) => ["delete-task", taskId] as const;

/**
 * True while the task's delete is on its way. The server announces a delete on the stream before
 * it answers the request, so the open task is read again and answers 404 a moment before the page
 * leaves: that is not "No such task" (the page would flash it) and not a failed refresh.
 */
export function useIsDeleting(taskId: string): boolean {
  return useIsMutating({ mutationKey: deleteTaskKey(taskId) }) > 0;
}

/**
 * Why a delete was refused, in the panel's words, from the refusal's code; the server's own words for
 * any other failure.
 */
export function deleteRefusal(error: Error): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "task_held":
        return "A session holds this task. Release it or cancel it first, then delete it.";
      case "task_has_dependents":
        return "Another task depends on this one. Change or delete that task first.";
    }
  }
  return error.message;
}

/** The board's four columns (lanes), left to right. */
export type Column = "queued" | "active" | "review" | "closed";

// One entry per TaskStatus: the compiler refuses a status without a column.
const COLUMN_OF: Record<TaskStatus, Column> = {
  queued: "queued",
  assigned: "active",
  in_progress: "active",
  blocked: "active",
  review: "review",
  done: "closed",
  failed: "closed",
  cancelled: "closed",
};

/** The lane's hue is the status it stands for: queued grey, active blue, review purple, closed green. */
export const LANES: { id: Column; title: string; subtitle: string; empty: string; tone: StatusTone }[] = [
  { id: "queued", title: "Queued", subtitle: "Waiting for a session", empty: "Nothing is waiting.", tone: "idle" },
  { id: "active", title: "Active", subtitle: "One session each", empty: "No session holds a task.", tone: "working" },
  { id: "review", title: "Review", subtitle: "A session says done: judge it", empty: "Nothing to judge.", tone: "review" },
  { id: "closed", title: "Closed", subtitle: "Done, failed or cancelled", empty: "Nothing closed yet.", tone: "done" },
];

export function columnOf(status: TaskStatus): Column {
  return COLUMN_OF[status];
}

/** How the cards of a lane are ordered: newest created first (the default), most urgent first, or by project. */
export type TaskSort = "created" | "priority" | "project";

export const TASK_SORTS: readonly { value: TaskSort; label: string }[] = [
  { value: "created", label: "Created" },
  { value: "priority", label: "Priority" },
  { value: "project", label: "Project" },
];

/** The sort in the address (`?sort=priority`); what it does not know is the default. */
export function readSort(params: URLSearchParams): TaskSort {
  const wanted = params.get("sort");
  return TASK_SORTS.find((s) => s.value === wanted)?.value ?? "created";
}

/**
 * The board's tasks by lane. The server sends them newest created first, then
 * most urgent first (live work before finished work), and that order is the
 * default inside each lane. "priority" puts the most urgent first (ties stay
 * newest first), and puts a blocked task first in Active: it is the one that
 * waits for you. "project" groups by project slug, tasks of no project last
 * (`slugOf` maps a project id to its slug).
 */
export function groupByLane(
  tasks: TaskSummary[],
  sort: TaskSort = "created",
  slugOf: (projectId: string) => string | undefined = () => undefined,
): Record<Column, TaskSummary[]> {
  const lanes: Record<Column, TaskSummary[]> = { queued: [], active: [], review: [], closed: [] };
  for (const task of tasks) lanes[columnOf(task.status)].push(task);
  // Array.prototype.sort is stable: the server's order survives inside each group.
  for (const lane of Object.values(lanes)) {
    if (sort === "priority") lane.sort((a, b) => b.priority - a.priority);
    if (sort === "project") {
      const slug = (t: TaskSummary) => (t.project_id ? (slugOf(t.project_id) ?? t.project_id) : null);
      lane.sort((a, b) => {
        const [x, y] = [slug(a), slug(b)];
        if (x === y) return 0;
        if (x === null) return 1;
        if (y === null) return -1;
        return x < y ? -1 : 1;
      });
    }
  }
  if (sort === "priority") {
    lanes.active.sort((a, b) => Number(b.status === "blocked") - Number(a.status === "blocked"));
  }
  return lanes;
}

/** The board's date window: local days, "YYYY-MM-DD", either end optional (`to` is the last day shown). */
export type DateRange = { from: string; to: string };

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** `value` if it is a real calendar day, else "". */
function validDay(value: string | null): string {
  if (!value || !DAY.test(value)) return "";
  const [y, m, d] = value.split("-").map(Number);
  const date = new Date(y, m - 1, d);
  return date.getFullYear() === y && date.getMonth() === m - 1 && date.getDate() === d ? value : "";
}

/** The range in the address (`?from=2026-11-01&to=2026-11-30`); a malformed day is ignored. */
export function readRange(params: URLSearchParams): DateRange {
  return { from: validDay(params.get("from")), to: validDay(params.get("to")) };
}

/** A local day as "YYYY-MM-DD", `daysAgo` days before `now`. */
export function dayString(now: Date, daysAgo = 0): string {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysAgo);
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-");
}

/** The presets of the range select: today, or the last N days counting today. */
export const RANGE_PRESETS: readonly { value: string; label: string; days: number }[] = [
  { value: "today", label: "Today", days: 0 },
  { value: "week", label: "Last 7 days", days: 6 },
  { value: "month", label: "Last 30 days", days: 29 },
];

/** The preset that `range` is exactly (open-ended up to now), or null: any range or a custom one. */
export function presetOf(range: DateRange, now: Date): string | null {
  if (!range.from || range.to) return null;
  return RANGE_PRESETS.find((p) => dayString(now, p.days) === range.from)?.value ?? null;
}

/**
 * The server's window for a range: local midnight of the first day to local midnight after the last
 * (the server's end is exclusive). An empty range is no window.
 */
export function createdWindow(range: DateRange): CreatedWindow {
  const at = (day: string, plus: number) => {
    const [y, m, d] = day.split("-").map(Number);
    return new Date(y, m - 1, d + plus).toISOString();
  };
  const window: CreatedWindow = {};
  if (range.from) window.created_from = at(range.from, 0);
  if (range.to) window.created_to = at(range.to, 1);
  return window;
}

/** The URL value of the "tasks without a project" filter; no slug can look like it. */
export const NO_PROJECT = "_none";

/**
 * The tasks of one project (`projectId`), of none (`null`), or all of them
 * (`undefined`). Order is kept.
 */
export function filterByProject(
  tasks: TaskSummary[],
  projectId: string | null | undefined,
): TaskSummary[] {
  return projectId === undefined ? tasks : tasks.filter((t) => t.project_id === projectId);
}

/** Closed tasks shown before "Show N older". */
export const CLOSED_VISIBLE = 3;

type ByStatus = TaskCounts["by_status"];

/** The true counts of one project (`null`: tasks without one), or of all of them (`undefined`). */
export function statusCounts(counts: TaskCounts, projectId: string | null | undefined): ByStatus {
  if (projectId === undefined) return counts.by_status;
  return counts.by_project.find((p) => p.project_id === projectId)?.by_status ?? ZERO_COUNTS;
}

/** Every task of the counts, whatever its status. */
export function statusTotal(by: ByStatus): number {
  return Object.values(by).reduce((sum, n) => sum + n, 0);
}

/**
 * How many tasks each project has (`null`: tasks without one), most first as the server sends them: the
 * server's counts when they came, else what the list holds.
 */
export function projectTotals(counts: TaskCounts | undefined, tasks: readonly TaskSummary[]): { projectId: string | null; count: number }[] {
  if (counts) {
    return counts.by_project.map((p) => ({ projectId: p.project_id, count: statusTotal(p.by_status) })).filter((p) => p.count > 0);
  }
  const listed = new Map<string | null, number>();
  for (const t of tasks) listed.set(t.project_id, (listed.get(t.project_id) ?? 0) + 1);
  return [...listed].map(([projectId, count]) => ({ projectId, count }));
}

const ZERO_COUNTS: ByStatus = {
  queued: 0,
  assigned: 0,
  in_progress: 0,
  blocked: 0,
  review: 0,
  done: 0,
  failed: 0,
  cancelled: 0,
};

/** How many tasks each lane holds, from the server's counts (the list is capped, the counts are not). */
export function laneTotals(by: ByStatus): Record<Column, number> {
  return {
    queued: by.queued,
    active: by.assigned + by.in_progress + by.blocked,
    review: by.review,
    closed: by.done + by.failed + by.cancelled,
  };
}

/** "7 done · 1 failed · 1 cancelled": how closed work ended, from `by` less what is on view (zero counts are left out). */
export function closedSummary(by: Pick<ByStatus, "done" | "failed" | "cancelled">, shown: TaskSummary[] = []): string {
  return (["done", "failed", "cancelled"] as const)
    .map((status) => [status, by[status] - shown.filter((t) => t.status === status).length] as const)
    .filter(([, n]) => n > 0)
    .map(([status, n]) => `${n} ${status}`)
    .join(" · ");
}

/** P0 to P3: the panel's four levels over the API's -1000..1000, clamped (a bigger number is more urgent). */
export type Priority = 0 | 1 | 2 | 3;

export function priorityLevel(priority: number): Priority {
  return Math.min(3, Math.max(0, Math.round(priority))) as Priority;
}

/** The sentence under the priority choice: what the level means and how it sorts. */
export function priorityHint(level: Priority): string {
  const word = ["normal", "soon", "high", "urgent"][level];
  const levels: Priority[] = [0, 1, 2, 3];
  const names = (list: Priority[]) =>
    list.length === 0 ? "" : list.length === 1 ? `P${list[0]}` : `${list.slice(0, -1).map((n) => `P${n}`).join(", ")} and P${list.at(-1)}`;
  const after = levels.filter((n) => n > level);
  const before = levels.filter((n) => n < level);
  const parts = [
    before.length > 0 && `picked before ${names(before)}`,
    after.length > 0 && `${before.length > 0 ? "" : "picked "}after ${names(after)}`,
  ].filter(Boolean);
  return `P${level} · ${word}: ${parts.join(", ")}`;
}

/** A task's short reference: an id from the API is 16 hex characters, a card needs a handful ("t-4f1c9d"). */
export function taskRef(taskId: string): string {
  return taskId.length <= 8 ? taskId : `t-${taskId.slice(0, 6)}`;
}

/** The hue of a spec's complexity on a tag: S is easy (green), XL is the one to watch (red). */
export function complexityTone(complexity: "S" | "M" | "L" | "XL"): StatusTone {
  const tones: Record<typeof complexity, StatusTone> = { S: "done", M: "working", L: "waiting", XL: "error" };
  return tones[complexity];
}

/** What stops a queued task from being assigned: the tasks it depends on that are not done yet. */
export function waitingOn(task: Pick<TaskSummary, "status" | "waiting_for">): TaskSummary["waiting_for"] {
  return task.status === "queued" ? task.waiting_for : [];
}

type Choice = Pick<TaskSummary, "task_id" | "title" | "status"> & { project_id: string | null };

/**
 * The tasks another one can wait for: those it waits for now first (also when the board, a capped
 * list, does not have them), then the open tasks of its project, then the other open ones. Left out:
 * the task itself, closed tasks (there is nothing to wait for) and those in `after`, which wait for it.
 */
export function dependencyChoices(
  board: readonly TaskSummary[],
  of: {
    taskId: string | undefined;
    projectId: string | null;
    chosen: readonly string[];
    known: readonly Pick<TaskSummary, "task_id" | "title" | "status">[];
    after: ReadonlySet<string>;
  },
): Choice[] {
  const byId = new Map<string, Choice>(of.known.map((t) => [t.task_id, { ...t, project_id: of.projectId }]));
  for (const t of board) byId.set(t.task_id, t);
  const chosen = of.chosen.map((id): Choice => byId.get(id) ?? { task_id: id, title: id, status: "queued", project_id: of.projectId });
  const taken = new Set(of.chosen);
  const open = board.filter(
    (t) => !taken.has(t.task_id) && t.task_id !== of.taskId && !of.after.has(t.task_id) && columnOf(t.status) !== "closed",
  );
  const own = open.filter((t) => t.project_id === of.projectId);
  return [...chosen, ...own, ...open.filter((t) => t.project_id !== of.projectId)];
}

/** One line on the Related tasks card: how far the work before this task is, else what else is linked. */
export function relatedCaption(related: RelatedTasks): string | undefined {
  const { before, after, filed } = related;
  if (before.length > 0) {
    const open = before.filter((t) => t.status !== "done").length;
    return open === 0 ? "Everything before it is done" : `${open} of ${before.length} before it still open`;
  }
  if (after.length > 0) return after.length === 1 ? "1 task waits for it" : `${after.length} tasks wait for it`;
  return filed.length > 0 ? `${filed.length} filed from this task` : undefined;
}

export const HELD: ReadonlySet<TaskStatus> = new Set(["assigned", "in_progress", "blocked"]);

// The same table as backend/src/beacon/domain/tasks.py, so the detail page
// offers only moves the server accepts (it re-checks every one anyway).
// "assigned" is left out: assigning goes through the Assign dialog.
export const MOVES: Record<TaskStatus, TaskStatus[]> = {
  queued: ["cancelled"],
  assigned: ["in_progress", "blocked", "review", "queued", "failed", "cancelled"],
  in_progress: ["blocked", "review", "done", "queued", "failed", "cancelled"],
  blocked: ["in_progress", "review", "queued", "failed", "cancelled"],
  review: ["done", "queued", "failed", "cancelled"],
  done: [],
  failed: ["queued", "cancelled"],
  cancelled: [],
};

/** "in_progress" -> "in progress". */
export function statusLabel(status: TaskStatus): string {
  return status.replace("_", " ");
}

// Mirrors backend/src/beacon/board/grants.py: one exact tool name, no
// patterns, no "allow everything". The server checks again.
const TOOL_NAME = /^[A-Za-z][A-Za-z0-9_-]{0,127}$/;
const BLANKET = new Set(["*", "all", "any", "everything"]);

/** Why `name` cannot be a permitted tool, or null when it can. */
export function toolProblem(name: string): string | null {
  if (BLANKET.has(name.trim().toLowerCase()))
    return `"${name}" is not a tool: name the tools this task needs`;
  if (!TOOL_NAME.test(name)) return `"${name}" is not a tool name (no patterns or spaces)`;
  return null;
}

/** "4:05" until `iso`, or "expired". */
export function countdown(iso: string, now: number = Date.now()): string {
  const seconds = Math.floor((new Date(iso).getTime() - now) / 1000);
  if (seconds <= 0) return "expired";
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

/**
 * Sessions a task may be assigned to: not ended, on the task's machine and
 * in its project (when the task names them). A stale session is included:
 * the operator may hand work to a quiet session that is still open. The
 * server checks the same rules.
 */
export function assignableSessions(
  task: Pick<TaskSummary, "machine" | "project_id">,
  sessions: SessionSummary[],
): SessionSummary[] {
  return sessions.filter(
    (s) =>
      s.status !== "done" &&
      (task.machine === null || s.machine === task.machine) &&
      (task.project_id === null || s.project_id === task.project_id),
  );
}

/** When a brief gets to its session, after "it reaches the session ...". */
export function briefArrives(session: Pick<SessionSummary, "status" | "stale"> | undefined): string {
  if (session?.stale) return "when it next reports";
  // A session between turns has none to end: only its next prompt can carry the brief.
  return session?.status === "idle" || session?.status === "ready" ? "with its next prompt" : "when its current turn ends";
}

/** session_id -> the task it holds, from the board's live leases. */
export function tasksBySession(tasks: TaskSummary[]): Map<string, TaskSummary> {
  const held = new Map<string, TaskSummary>();
  for (const task of tasks) {
    if (task.assignment) held.set(task.assignment.session_id, task);
  }
  return held;
}

/** A clock that ticks every `ms`, for countdowns; the timer stops with the component. */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(timer);
  }, [ms]);
  return now;
}

/**
 * How much of its lease a session has left, 0 to 1, or null when it cannot
 * be told. The server sends only the expiry, which is the later of the claim
 * and the session's last event plus the staleness threshold; so the whole
 * span (the threshold) is that expiry minus the same later instant.
 */
export function leaseFraction(
  lease: Pick<Assignment, "claimed_at" | "lease_expires_at">,
  lastEventAt: string | undefined,
  now: number = Date.now(),
): number | null {
  if (lease.lease_expires_at === null || lastEventAt === undefined) return null;
  const expires = Date.parse(lease.lease_expires_at);
  const start = Math.max(Date.parse(lease.claimed_at), Date.parse(lastEventAt));
  const span = expires - start;
  if (span <= 0) return null;
  return Math.min(1, Math.max(0, (expires - now) / span));
}

/** "4f1c…a2": enough of a session id to tell sessions apart on a card. */
export function shortId(id: string): string {
  return id.length <= 8 ? id : `${id.slice(0, 4)}…${id.slice(-2)}`;
}
