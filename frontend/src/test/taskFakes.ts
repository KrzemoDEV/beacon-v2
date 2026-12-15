import type { TaskCounts } from "../api/client";
import type { SpecOut } from "../api/tasks";

/** An execution spec that finished, as the API sends it; override what a test is about. */
export function spec(overrides: Partial<SpecOut> = {}): SpecOut {
  return {
    spec_id: "sp1",
    task_id: "t1",
    project_id: null,
    is_current: true,
    status: "done",
    state: "generated",
    model: "orchestrator",
    inputs_sha: "sha",
    stale: false,
    complexity: "M",
    complexity_reason: "Two modules and a migration.",
    model_tier: "standard",
    suggested_model: "orchestrator",
    approach: ["Add the column with a downgrade.", "Show it in the admin log."],
    tests: ["migration round trip"],
    risks: ["The backfill touches every row."],
    open_questions: ["Should credit notes follow the same rule?"],
    sources: [
      { kind: "brief", ref: "", title: "the brief" },
      { kind: "criteria", ref: "2", title: "acceptance criteria" },
      { kind: "ledger", ref: "#12", title: "Migrations ship a downgrade" },
      { kind: "kb", ref: "projects/p/adr/ADR-003.md", title: "ADR-003 Webhook retries" },
      { kind: "code", ref: "models/webhook.py", title: "models/webhook.py" },
    ],
    error: null,
    created_at: "2026-11-21T11:58:00Z",
    started_at: "2026-11-21T11:58:10Z",
    finished_at: "2026-11-21T11:59:00Z",
    created_by_kind: "human",
    created_by_id: "owner",
    edited_at: null,
    edited_by_id: null,
    ...overrides,
  };
}

/** A spec that has not produced anything yet: queued or running. */
export function openSpec(status: "queued" | "running", overrides: Partial<SpecOut> = {}): SpecOut {
  return spec({
    status,
    state: "generating",
    complexity: null,
    complexity_reason: null,
    model_tier: null,
    suggested_model: null,
    approach: [],
    tests: [],
    risks: [],
    open_questions: [],
    sources: [],
    finished_at: null,
    ...overrides,
  });
}

const ZERO = { queued: 0, assigned: 0, in_progress: 0, blocked: 0, review: 0, done: 0, failed: 0, cancelled: 0 };

/** `GET /api/tasks/counts`: the overall counts and one row per project (`null`: no project). */
export function counts(by_status: Partial<TaskCounts["by_status"]>, by_project: Record<string, Partial<TaskCounts["by_status"]>> = {}): TaskCounts {
  return {
    by_status: { ...ZERO, ...by_status },
    by_project: Object.entries(by_project).map(([project_id, by]) => ({ project_id: project_id === "none" ? null : project_id, by_status: { ...ZERO, ...by } })),
  };
}
