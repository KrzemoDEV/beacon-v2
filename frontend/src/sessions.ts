import type {
  MachineSummary,
  Project,
  SessionStatus,
  SessionSummary,
  TaskCounts,
} from "./api/client";
import type { SessionFilter, SessionStats } from "./api/sessions";
import type { BarSegment, Tone } from "./components/ui";
import { CUT_MARK, describeEvent, parseToolMessage } from "./eventText";

/** Newest activity first, the same order the backend returns. */
export function sortSessions(sessions: SessionSummary[]): SessionSummary[] {
  return [...sessions].sort((a, b) =>
    b.last_event_received_at.localeCompare(a.last_event_received_at),
  );
}

/**
 * Replace the session with the same id, or add it.
 *
 * Normally the list is re-sorted, so the session with the newest activity
 * moves to the top. With `inPlace` (the pointer is over the table) an
 * existing row is updated where it is and a new one goes on top, so a row
 * never moves away from under a click.
 */
export function upsertSession(
  sessions: SessionSummary[],
  updated: SessionSummary,
  { inPlace = false }: { inPlace?: boolean } = {},
): SessionSummary[] {
  const index = sessions.findIndex((s) => s.session_id === updated.session_id);
  if (!inPlace) {
    const others = sessions.filter((s) => s.session_id !== updated.session_id);
    return sortSessions([...others, updated]);
  }
  if (index === -1) return [updated, ...sessions];
  return sessions.map((s, i) => (i === index ? updated : s));
}

/**
 * `upsertSession`, except for a session that belongs to no project: the
 * sessions list shows linked sessions only (the server hides the others), so
 * such a session is removed from it. This happens when a repository leaves a
 * project and its sessions lose their link. An archived session is removed
 * too: the live lists leave archived sessions out.
 */
export function applySessionUpdate(
  sessions: SessionSummary[],
  updated: SessionSummary,
  options: { inPlace?: boolean } = {},
): SessionSummary[] {
  if (updated.project_id === null || updated.archived_at !== null) {
    return sessions.filter((s) => s.session_id !== updated.session_id);
  }
  return upsertSession(sessions, updated, options);
}

/** "12 s", "4 min", "3 h", "2 d" for a number of seconds. */
export function span(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} d`;
}

/** "12 s", "4 min", "3 h", "2 d" since an ISO timestamp. */
export function ago(iso: string, now: number = Date.now()): string {
  return span(Math.max(0, Math.round((now - Date.parse(iso)) / 1000)));
}

// --- the summary strip -------------------------------------------------------

/** The statuses in the order the board's bars, legends and tabs show them. */
export const STATUS_ORDER: SessionStatus[] = ["working", "ready", "waiting", "error", "idle", "done"];

/** The word for a status: `ready` is a finished prompt, `done` a closed session, never finished work. */
export const STATUS_LABEL: Record<SessionStatus, string> = {
  working: "working",
  ready: "your turn",
  waiting: "waiting",
  error: "error",
  idle: "idle",
  done: "ended",
};

/** What the board needs of the counts: the fleet's (`SessionStats`) or one machine's. */
export type SessionCounts = Pick<SessionStats, "by_status" | "stale" | "alerting" | "oldest_alert_at">;

/**
 * The counts the board shows for a machine filter: that machine's share of the server's counts (a
 * machine with no linked session has none: all zero), or the fleet's when there is no filter.
 */
export function countsFor(stats: SessionStats | undefined, machine: string | null): SessionCounts | undefined {
  if (!stats || machine === null) return stats;
  const share = stats.by_machine.find((entry) => entry.machine === machine);
  return (
    share ?? {
      by_status: { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 },
      stale: 0,
      alerting: 0,
      oldest_alert_at: null,
    }
  );
}

/** The board's address filtered to one machine's sessions. */
export function machineSessionsPath(machine: string): string {
  return `/sessions?${new URLSearchParams({ machine })}`;
}

/** What a list the server filters is, in words: "ended sessions", "sessions on studio". */
export function listName({ status, machine }: SessionFilter): string {
  return `${status ? `${STATUS_LABEL[status]} ` : ""}sessions${machine ? ` on ${machine}` : ""}`;
}

/** The session counts as the segments of a stacked bar, in `STATUS_ORDER`. */
export function statusSegments(counts: SessionStats["by_status"]): BarSegment[] {
  return STATUS_ORDER.map((status) => ({ label: STATUS_LABEL[status], count: counts[status], tone: status }));
}

/**
 * The sessions that need a human: the server's `alerting` flag (your turn, waiting
 * or error, not acknowledged since the last event), longest wait first. The
 * wait is measured from Beacon's receive time, like `stale`.
 */
export function needsYou(sessions: SessionSummary[]): SessionSummary[] {
  return sessions
    .filter((s) => s.alerting)
    .sort((a, b) => Date.parse(a.last_event_received_at) - Date.parse(b.last_event_received_at));
}

/** Tasks that are somewhere between a session picking them up and the review ending: not queued, not closed. */
export function tasksInFlight(counts: TaskCounts["by_status"]): number {
  return counts.assigned + counts.in_progress + counts.blocked + counts.review;
}

export type TaskBar = { key: string; label: string; count: number; tone: Tone };

/** The bars of the "Tasks by status" tile: queued, active (assigned or in progress), blocked, review, done, failed. */
export function taskBars(counts: TaskCounts["by_status"]): TaskBar[] {
  return [
    { key: "queued", label: "Queued", count: counts.queued, tone: "idle" },
    { key: "active", label: "Active", count: counts.assigned + counts.in_progress, tone: "working" },
    { key: "blocked", label: "Blocked", count: counts.blocked, tone: "waiting" },
    { key: "review", label: "Review", count: counts.review, tone: "review" },
    { key: "done", label: "Done", count: counts.done, tone: "done" },
    { key: "failed", label: "Failed", count: counts.failed, tone: "error" },
  ];
}

export type ProjectRow = {
  projectId: string;
  /** The project's name; its id until the projects are loaded. */
  name: string;
  total: number;
  segments: BarSegment[];
};

/** Projects with sessions, the busiest first: the rows of the "Projects" tile. */
export function projectRows(stats: SessionStats, projects: Project[] | undefined): ProjectRow[] {
  const names = new Map(projects?.map((p) => [p.project_id, p.name]));
  return stats.by_project
    .map((p) => ({
      projectId: p.project_id,
      name: names.get(p.project_id) ?? p.project_id,
      total: STATUS_ORDER.reduce((sum, status) => sum + p.by_status[status], 0),
      segments: statusSegments(p.by_status),
    }))
    .filter((row) => row.total > 0)
    .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
}

/**
 * The enrolled machine that has been quiet longest (the sidebar's count of
 * reporting machines is `machineCounts`). One never seen is the quietest.
 */
export function quietestMachine(
  machines: MachineSummary[],
): { name: string; lastSeenAt: string | null } | null {
  const since = (m: MachineSummary) => (m.last_seen_at ? Date.parse(m.last_seen_at) : -Infinity);
  const quiet = machines
    .filter((m) => !m.revoked_at)
    .reduce<MachineSummary | null>((worst, m) => (worst === null || since(m) < since(worst) ? m : worst), null);
  return quiet && { name: quiet.name, lastSeenAt: quiet.last_seen_at };
}

// --- one line of a session's last message ------------------------------------

const WANTS: Record<string, string> = {
  Bash: "wants to run",
  Read: "wants to read",
  Edit: "wants to edit",
  MultiEdit: "wants to edit",
  Write: "wants to edit",
  NotebookEdit: "wants to edit",
};

/** What the panel shows for a session's last message (see `describeMessage`). */
export type MessageParts = {
  /** Small uppercase label for a message that is not a tool call: NOTICE, ENDED, FAILED. */
  kicker: string | null;
  /** The tool the message is about, for the tool chip. */
  tool: string | null;
  /** A phrase in the status colour in front of the text: "wants to run", "failed". */
  verb: string | null;
  /** The message itself, without the tool name. */
  text: string;
  /** True when the text is a command or a path (set in monospace). */
  mono: boolean;
};

/** Which of a session's two kinds of "turn" a message is: the user's prompt or the final answer. */
export type TurnKind = NonNullable<SessionSummary["last_turn_kind"]>;

/** What a row or the Last message card shows for a session (see `shownMessage`). */
export type ShownMessage =
  /** The newest event's message of any kind: a permission request, a failure, or (as a fallback) a tool call. */
  | { source: "current"; message: string | null }
  /** The newest prompt or final answer; tool calls never replace it. */
  | { source: "turn"; turn: TurnKind; message: string }
  /** The session has no prompt or answer yet. */
  | { source: "none" };

type MessageSource = Pick<
  SessionSummary,
  "status" | "last_message" | "last_turn_kind" | "last_turn_message"
>;

/**
 * Which text to show for a session: by default only its newest prompt or
 * final answer, so a working session reads as the question it is working on,
 * not as the last `Bash:` call.
 *
 * Waiting and error are the exception, on purpose: the session needs the
 * human, and the reason is the current message ("wants to run rm -rf ..."),
 * which an old answer must never hide.
 *
 * With `fallbackToCurrent` a session that has no turn yet shows its current
 * message (the detail page), instead of nothing (the monitor).
 */
export function shownMessage(
  s: MessageSource,
  { fallbackToCurrent = false }: { fallbackToCurrent?: boolean } = {},
): ShownMessage {
  if (s.status === "waiting" || s.status === "error") {
    return { source: "current", message: s.last_message };
  }
  if (s.last_turn_kind && s.last_turn_message?.trim()) {
    return { source: "turn", turn: s.last_turn_kind, message: s.last_turn_message };
  }
  return fallbackToCurrent ? { source: "current", message: s.last_message } : { source: "none" };
}

/**
 * Read a session's last message and status as the reporter wrote them
 * (`build_message` in reporter/beacon_reporter.py): a tool call is
 * "Tool: detail", a Notification is free text, a Stop is the assistant's last
 * words, a SessionEnd has none. The status says which hook it was.
 */
export function describeMessage(status: SessionStatus, message: string | null): MessageParts {
  const text = message?.trim() ?? "";
  // Without a hook name only the tools the reporter is known to name count, so
  // a prompt that happens to start "Note: ..." is not mistaken for a tool.
  const tool = parseToolMessage(text);
  if (tool) {
    const verb = status === "waiting" ? (WANTS[tool.name] ?? "wants to use") : status === "error" ? "failed" : null;
    return { kicker: null, tool: tool.name, verb, text: tool.argument, mono: true };
  }
  const prose = { tool: null, verb: null, mono: false };
  switch (status) {
    case "waiting":
      return { ...prose, kicker: "Notice", text };
    case "error":
      return { ...prose, kicker: "Failed", text };
    case "done":
      return { ...prose, kicker: "Ended", text: text || "session closed" };
    default:
      return { ...prose, kicker: null, text };
  }
}

// --- the one-line summary of a session's message ---------------------------------

/** A session's message as a card or a row shows it: what kind it is, then the text. */
export type MessageLine = {
  /** "Prompt", "Finished", "Notice", "Failed", "Wants to run": small and in the status hue. Empty when there is nothing to say. */
  kind: string;
  text: string;
  /** The text is a command or a path: set it in monospace. */
  mono: boolean;
  /** The whole message as it was reported, for a tooltip. */
  full: string | null;
};

const NO_MESSAGE: MessageLine = { kind: "", text: "No message yet", mono: false, full: null };

/**
 * What to print for a session's message (`shownMessage` decides which one): the newest prompt or
 * final answer, or, for a session that waits or failed, the current message. The text was
 * reported by the session, so it is cleaned (`describeEvent`) and shown as plain text.
 */
export function messageLine(
  s: MessageSource & Pick<SessionSummary, "cwd">,
): MessageLine {
  const shown = shownMessage(s);
  if (shown.source === "none") return NO_MESSAGE;

  if (shown.source === "turn") {
    // The hook is known, so a prompt that starts "Bash: ..." is not taken for a tool call.
    const description = describeEvent(
      { hook_event_name: shown.turn === "prompt" ? "UserPromptSubmit" : "Stop", status: "idle", message: shown.message },
      { cwd: s.cwd },
    );
    if (!description.summary) return NO_MESSAGE;
    return {
      kind: description.label,
      text: description.summary + (description.truncated ? CUT_MARK : ""),
      mono: false,
      full: shown.message,
    };
  }

  const message = shown.message;
  if (!message?.trim()) return NO_MESSAGE;
  const parts = describeMessage(s.status, message);
  // No hook name: the kind is guessed from the text and the status.
  const description = describeEvent({ hook_event_name: null, status: s.status, message }, { cwd: s.cwd });
  const verb = parts.verb ? parts.verb.charAt(0).toUpperCase() + parts.verb.slice(1) : null;
  const text = description.path ? description.path.dir + description.path.name : description.summary;
  return {
    kind: verb ?? parts.kicker ?? parts.tool ?? "",
    text: text + (description.truncated ? CUT_MARK : ""),
    mono: description.mono,
    full: message,
  };
}
