import { request } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type SpecOut = components["schemas"]["SpecOut"];
export type SpecEdit = components["schemas"]["SpecEdit"];
export type SpecSource = components["schemas"]["Source"];
export type SpecStatus = components["schemas"]["SpecStatus"];
export type DraftRequest = components["schemas"]["DraftRequest"];
export type Complexity = NonNullable<SpecOut["complexity"]>;

const task = (taskId: string) => `/api/tasks/${encodeURIComponent(taskId)}`;
const spec = (specId: string) => `/api/task-specs/${encodeURIComponent(specId)}`;

/** What the Tasks pages add to `api`: execution specs (docs/specs.md). */
export const taskApi = {
  /** Queue a generation for a task that exists; answers 202 with the queued spec. */
  generateSpec: (taskId: string, model: string, replaceEdits = false) =>
    request<SpecOut>(`${task(taskId)}/spec/generate`, {
      method: "POST",
      body: JSON.stringify({ model, replace_edits: replaceEdits }),
    }),
  /** Remove the task's spec with its earlier generations (idempotent). */
  deleteSpec: (taskId: string) => request<void>(`${task(taskId)}/spec`, { method: "DELETE" }),
  /** Queue a generation for a task the New task window has not created yet. */
  createDraft: (body: DraftRequest) =>
    request<SpecOut>("/api/task-specs", { method: "POST", body: JSON.stringify(body) }),
  spec: (specId: string) => request<SpecOut>(spec(specId)),
  /** Replace the content of a finished spec (a PUT: every field is sent). */
  editSpec: (specId: string, body: SpecEdit) =>
    request<SpecOut>(spec(specId), { method: "PUT", body: JSON.stringify(body) }),
};
