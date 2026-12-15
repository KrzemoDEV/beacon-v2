import { useQuery } from "@tanstack/react-query";
import { ApiError } from "./api/client";
import { taskApi, type Complexity, type SpecOut, type SpecSource } from "./api/tasks";
import type { StatusTone } from "./components/ui/tones";

// One execution spec lives under ["task-spec", specId]. The layout invalidates it when a
// `task_spec` frame names that spec (a draft finished writing, failed or was edited), so
// the Tasks views read their spec with this key and need no polling of their own.
export const taskSpecsKey = ["task-spec"] as const;
export const taskSpecKey = (specId: string) => ["task-spec", specId] as const;

/** While a draft is queued or running the page also asks now and then: a missed frame must not leave it spinning. */
const OPEN_REFRESH_MS = 5_000;

/** A draft spec (the New task window's), read by id; `null` while there is none. */
export function useDraftSpec(specId: string | null) {
  return useQuery({
    queryKey: taskSpecKey(specId ?? ""),
    queryFn: () => taskApi.spec(specId ?? ""),
    enabled: specId !== null,
    refetchInterval: (query) => (query.state.data && isGenerating(query.state.data) ? OPEN_REFRESH_MS : false),
  });
}

/** A generation is queued or running: the spec on screen is not final yet. */
export function isGenerating(spec: Pick<SpecOut, "status">): boolean {
  return spec.status === "queued" || spec.status === "running";
}

/** What the spec's pill says and in which hue: the word is the meaning, the lamp only decorates it. */
export function specPill(spec: Pick<SpecOut, "status" | "state">): { tone: StatusTone; label: string } {
  if (spec.status === "queued") return { tone: "idle", label: "queued" };
  if (spec.status === "running") return { tone: "working", label: "generating" };
  if (spec.status === "failed") return { tone: "error", label: "failed" };
  return spec.state === "edited" ? { tone: "done", label: "edited by you" } : { tone: "done", label: "generated" };
}

const COMPLEXITY_WORD: Record<Complexity, string> = { S: "small", M: "medium", L: "large", XL: "extra large" };
export const COMPLEXITIES: readonly Complexity[] = ["S", "M", "L", "XL"];

export function complexityWord(complexity: Complexity): string {
  return COMPLEXITY_WORD[complexity];
}

/** "standard · orchestrator": the model tier and the model configured for it (when there is one). */
export function suggestedModel(spec: Pick<SpecOut, "model_tier" | "suggested_model">): string | null {
  if (spec.model_tier === null) return null;
  return spec.suggested_model ? `${spec.model_tier} · ${spec.suggested_model}` : spec.model_tier;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "from the brief, the criteria, 2 ledger entries, 2 KB pages and the repository": what the model read. */
export function sourcesLine(sources: readonly SpecSource[]): string {
  const count = (kind: SpecSource["kind"]) => sources.filter((s) => s.kind === kind).length;
  const parts: string[] = [];
  if (count("brief") > 0) parts.push("the brief");
  if (count("criteria") > 0) parts.push("the criteria");
  if (count("ledger") > 0) parts.push(plural(count("ledger"), "ledger entry", "ledger entries"));
  if (count("kb") > 0) parts.push(plural(count("kb"), "KB page"));
  if (count("code") > 0) parts.push("the repository");
  if (parts.length === 0) return "from no context";
  const last = parts.pop();
  return `from ${parts.length > 0 ? `${parts.join(", ")} and ` : ""}${last}`;
}

/** One source as a tag's words: `ledger #12 · Migrations ship a downgrade`, `KB · Runbook`, `code · models/webhook.py`. */
export function sourceLabel(source: SpecSource): string {
  switch (source.kind) {
    case "brief":
      return "brief";
    case "criteria":
      return `criteria · ${source.ref}`;
    case "ledger":
      return `ledger ${source.ref} · ${source.title}`;
    case "kb":
      return `KB · ${source.title}`;
    case "code":
      return `code · ${source.ref}`;
  }
}

/** The one line a collapsed spec shows: "M · medium · suggested standard model · 4 steps · 2 risks". */
export function specSummary(spec: SpecOut): string {
  const parts: string[] = [];
  if (spec.complexity) parts.push(`${spec.complexity} · ${complexityWord(spec.complexity)}`);
  if (spec.model_tier) parts.push(`suggested ${spec.model_tier} model`);
  if (spec.approach.length > 0) parts.push(plural(spec.approach.length, "step"));
  if (spec.tests.length > 0) parts.push(plural(spec.tests.length, "test area"));
  if (spec.risks.length > 0) parts.push(plural(spec.risks.length, "risk"));
  if (spec.open_questions.length > 0) parts.push(plural(spec.open_questions.length, "open question"));
  return parts.join(" · ");
}

/** What the agent was given, from `AssignmentOut.spec_sent`: the whole spec or only a pointer to the `task_spec` tool. */
export function specSentLine(sent: "whole" | "pointer" | null | undefined): string | null {
  if (sent === "whole") return "The session got the whole spec with its brief.";
  if (sent === "pointer") return "The spec did not fit the brief: the session got a pointer and reads it with its task_spec tool.";
  return null;
}

/** What went wrong with a spec request, by the server's `code`; null when the code is not one a spec request has. */
export function specRefusal(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  switch (error.code) {
    case "ai_off":
      return "AI is off, so no spec can be written. Set it up in Settings, or write the plan in the brief.";
    case "unknown_model":
      return "That model is not offered any more. Choose another one.";
    case "spec_rate_limited":
      return error.message;
    case "spec_generating":
      return "A spec for this task is being written already. It appears here when it is done.";
    case "spec_not_editable":
      return "This spec cannot be edited now: it is not the task's current one, or a new one is on its way.";
    case "project_archived":
      return "The project is archived: its tasks cannot get a spec.";
    default:
      return null;
  }
}

/** True when the refusal is "your edits would be lost" (`spec_edited`): the person has to confirm the replacement. */
export function isEditedRefusal(error: unknown): boolean {
  return error instanceof ApiError && error.code === "spec_edited";
}
