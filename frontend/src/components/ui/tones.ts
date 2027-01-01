import type { TaskStatus } from "../../api/client";

/** The statuses of a session, a task or a result (guide: "Status hues"). `ready`: a finished prompt, your turn. */
export type StatusTone = "working" | "ready" | "waiting" | "error" | "done" | "idle" | "review";

/** The hue of a section of the panel; only on its nav item, headers and KPI chips. */
export type SectionTone = "sessions" | "tasks" | "machines" | "projects" | "chat";

/** Any hue a component can take: a status, a section, the signal, or none (muted ink). */
export type Tone = StatusTone | SectionTone | "accent" | "neutral";

/** The tone of a lamp or a pill: a status, "stale" (the idle hue, hollow) or the signal. */
export type PillTone = StatusTone | "stale" | "accent";

/**
 * The hue of a task's status (guide table): assigned and in progress are
 * "working", blocked "waiting", failed "error", queued and cancelled "idle".
 */
export function taskTone(status: TaskStatus): StatusTone {
  switch (status) {
    case "assigned":
    case "in_progress":
      return "working";
    case "blocked":
      return "waiting";
    case "failed":
      return "error";
    case "queued":
    case "cancelled":
      return "idle";
    case "review":
      return "review";
    case "done":
      return "done";
  }
}

/** Joins class names, skipping the empty ones. */
export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}
