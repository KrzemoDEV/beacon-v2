import { skipToken, useQuery } from "@tanstack/react-query";
import { api, type AgentAction, type EnrollmentStatus, type MachineSummary } from "./api/client";
import type { PillTone, StatusTone } from "./components/ui";
import { span } from "./sessions";

type AgentStatus = MachineSummary["agent"];

/** What the Machines page says about one enrolled machine, as a word. */
export type MachineState = "reporting" | "stale" | "no report yet" | "revoked";

/**
 * A machine's state, derived from what the API gives: a revoked machine is
 * revoked; otherwise it is reporting while its last report is within the
 * staleness limit (the same limit the sidebar's "Machines" count uses).
 */
export function machineState(
  machine: MachineSummary,
  staleAfterSeconds: number,
  now: number,
): MachineState {
  if (machine.revoked_at) return "revoked";
  if (!machine.last_seen_at) return "no report yet";
  const silentFor = (now - Date.parse(machine.last_seen_at)) / 1000;
  return silentFor <= staleAfterSeconds ? "reporting" : "stale";
}

/** The state pill of a card: the hue and the words ("stale · 19 h": the age is part of the word). */
export function statePill(
  machine: MachineSummary,
  state: MachineState,
  now: number,
): { tone: PillTone; label: string } {
  switch (state) {
    case "reporting":
      return { tone: "done", label: "reporting" };
    case "stale":
      return { tone: "stale", label: `stale · ${machine.last_seen_at ? span(secondsSince(machine.last_seen_at, now)) : "?"}` };
    case "no report yet":
      return { tone: "idle", label: "no report yet" };
    case "revoked":
      return { tone: "idle", label: "revoked" };
  }
}

function secondsSince(iso: string, now: number): number {
  return Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
}

/** "up 6 h", "since 19 h": a span with its lead word. */
function spanSince(lead: string, iso: string | null | undefined, now: number): string | null {
  return iso ? `${lead} ${span(secondsSince(iso, now))}` : null;
}

// --- grouping -----------------------------------------------------------------------

// Reporting machines first, then the ones that never reported (just enrolled), then the silent ones.
const RANK: Record<MachineState, number> = { reporting: 0, "no report yet": 1, stale: 2, revoked: 3 };

/**
 * The page's two lists: enrolled machines, reporting first (the API's order, newest enrollment
 * first, is kept inside each group), and the revoked ones.
 */
export function groupMachines(
  machines: MachineSummary[],
  staleAfterSeconds: number,
  now: number,
): { enrolled: MachineSummary[]; revoked: MachineSummary[] } {
  const ranked = machines.map((machine) => ({
    machine,
    rank: RANK[machineState(machine, staleAfterSeconds, now)],
  }));
  // `sort` is stable: equal ranks keep the API's order.
  const enrolled = ranked
    .filter((r) => r.rank < RANK.revoked)
    .sort((a, b) => a.rank - b.rank)
    .map((r) => r.machine);
  const revoked = ranked.filter((r) => r.rank === RANK.revoked).map((r) => r.machine);
  return { enrolled, revoked };
}

// --- the agent row ---------------------------------------------------------------------

/** What WebSocket and Beacon close codes mean, for the line under "Agent offline". */
const CLOSE_REASONS: Record<number, string> = {
  1000: "normal",
  1001: "going away",
  1006: "abnormal",
  4400: "protocol error",
  4401: "token revoked",
  4403: "agent switched off",
  4409: "replaced by a newer connection",
  4426: "no common protocol version",
  4429: "too many messages",
};

export function closeCodeText(code: number): string {
  const reason = CLOSE_REASONS[code];
  return reason ? `closed ${code} (${reason})` : `closed ${code}`;
}

export type AgentLine = {
  tone: "done" | "waiting" | "idle";
  label: string;
  detail: string;
  /** Whether the machine has an agent the "Beacon may start sessions" switch can speak for. */
  switchable: boolean;
};

function version(agent: AgentStatus): string | null {
  const v = agent.agent_version;
  return v ? (v.startsWith("v") ? v : `v${v}`) : null;
}

/** The agent row of a machine card: a lamp tone, the state in words, and one line of detail. */
export function agentLine(agent: AgentStatus, now: number): AgentLine {
  if (!agent.available) {
    return {
      tone: "idle",
      label: "Agents are off",
      detail: "This Beacon does not accept agents: they are turned off in its configuration.",
      switchable: false,
    };
  }
  if (!agent.enabled && agent.refused_at && agent.state !== "connected") {
    return {
      tone: "waiting",
      label: "An agent tried to connect, allow it",
      detail: `tried ${span(secondsSince(agent.refused_at, now))} ago · allow it to let Beacon start sessions`,
      switchable: true,
    };
  }
  // "not_installed" means no agent has ever connected. A switched-off machine is refused before
  // that could happen, so the switch has to be offered here or it can never be turned on.
  if (agent.state === "not_installed") {
    return {
      tone: "idle",
      ...(agent.enabled
        ? {
            label: "Waiting for the agent",
            detail: "Allowed, but no agent has connected yet. To connect now, run beacon-agent reconnect on the machine.",
          }
        : {
            label: "No agent connected yet",
            detail: "Reports through hooks only; install beacon-agent and allow it to let Beacon start sessions",
          }),
      switchable: true,
    };
  }
  if (agent.state === "offline") {
    const parts = [
      spanSince("since", agent.disconnected_at, now),
      agent.close_code != null ? closeCodeText(agent.close_code) : null,
      version(agent),
    ];
    return { tone: "waiting", label: "Agent offline", detail: parts.filter(Boolean).join(" · "), switchable: true };
  }
  const managed = agent.managed_sessions ?? 0;
  const parts = [
    version(agent),
    spanSince("up", agent.connected_at, now),
    agent.enabled
      ? agent.managed_sessions == null
        ? null
        : `${managed} managed ${managed === 1 ? "session" : "sessions"}`
      : "Beacon starts no sessions here",
  ];
  return { tone: "done", label: "Agent connected", detail: parts.filter(Boolean).join(" · "), switchable: true };
}

// --- the agent's actions ------------------------------------------------------------------

// A `Map`, not an object: a kind or state is the server's word, and "constructor" is not in a Map.
const ACTION_LABELS = new Map([
  ["list_sessions", "List sessions"],
  ["start_session", "Start session"],
  ["send_input", "Send input"],
  ["stop_session", "Stop session"],
  ["kill_session", "End session"],
  ["review_pull", "Review pull request"],
]);

/** What an action does, in words; a kind this panel does not know reads under its own word. */
export function actionLabel(kind: string): string {
  return ACTION_LABELS.get(kind) ?? kind;
}

const ACTION_STATES = new Map<string, { tone: StatusTone; label: string }>([
  ["queued", { tone: "idle", label: "queued" }],
  ["sent", { tone: "working", label: "sent" }],
  ["accepted", { tone: "working", label: "running" }],
  ["succeeded", { tone: "done", label: "succeeded" }],
  ["failed", { tone: "error", label: "failed" }],
  ["rejected", { tone: "error", label: "rejected" }],
  ["expired", { tone: "error", label: "expired" }],
]);

export type ActionOutcome = {
  tone: StatusTone;
  label: string;
  /** Why it did not work: the message and the code, or whichever there is. */
  error: string | null;
  /** How the session of an action that worked ended, when it ended badly. */
  note: string | null;
};

/** How an agent action stands: the pill, the error, and what became of the session it started. */
export function actionOutcome(action: AgentAction): ActionOutcome {
  const { error_message: message, error_code: code } = action;
  return {
    ...(ACTION_STATES.get(action.state) ?? { tone: "idle", label: action.state }),
    error: message && code ? `${message} (${code})` : (message ?? code),
    note: exitNote(action.result?.exit),
  };
}

/** `result.exit` is the agent's report and untyped in the API, so each field is checked. */
function exitNote(exit: unknown): string | null {
  if (typeof exit !== "object" || exit === null) return null;
  if ("exit_code" in exit && typeof exit.exit_code === "number" && exit.exit_code !== 0) {
    return `The session then ended with exit code ${exit.exit_code}`;
  }
  return "is_error" in exit && exit.is_error === true ? "The session then ended with an error" : null;
}

// --- the revoke confirmation ----------------------------------------------------------

/** The three facts under "Revoke laptop?": what the person is about to cut off. */
export function revokeFacts(
  machine: MachineSummary,
  now: number,
): { lastReport: string; agent: string; sessions: string } {
  const { agent, sessions } = machine;
  const agentFact =
    agent.state === "connected"
      ? "connected"
      : agent.state === "offline"
        ? `offline ${spanSince("since", agent.disconnected_at, now) ?? ""}`.trim()
        : "none installed";
  const sessionsFact =
    sessions.live === 0
      ? "none running"
      : sessions.stale > 0
        ? `${sessions.live} not finished, ${sessions.stale} stale`
        : `${sessions.live} not finished`;
  return {
    lastReport: machine.last_seen_at ? `${span(secondsSince(machine.last_seen_at, now))} ago` : "never",
    agent: agentFact,
    sessions: sessionsFact,
  };
}

// --- the KPI row -------------------------------------------------------------------------

export type Fleet = {
  total: number;
  reporting: number;
  /** Enrolled machines that reported once but have been silent too long. */
  stale: string[];
  /** Enrolled machines that have never reported. */
  noReport: string[];
  agentsConnected: number;
  agentsOffline: string[];
  agentsNone: string[];
  /** Sessions Beacon runs through connected agents, and where. */
  managed: { total: number; by: { name: string; count: number }[] };
  /** Machines per tool, most common first. */
  tools: { tool: string; machines: number }[];
};

/** The page's headline numbers over the enrolled (not revoked) machines. */
export function summarizeFleet(enrolled: MachineSummary[], staleAfterSeconds: number, now: number): Fleet {
  const stale: string[] = [];
  const noReport: string[] = [];
  const agentsOffline: string[] = [];
  const agentsNone: string[] = [];
  const managedBy: { name: string; count: number }[] = [];
  const perTool = new Map<string, number>();
  let reporting = 0;
  let agentsConnected = 0;

  for (const m of enrolled) {
    const state = machineState(m, staleAfterSeconds, now);
    if (state === "reporting") reporting += 1;
    else if (state === "stale") stale.push(m.name);
    else noReport.push(m.name);

    if (m.agent.state === "connected") {
      agentsConnected += 1;
      const count = m.agent.managed_sessions ?? 0;
      if (count > 0) managedBy.push({ name: m.name, count });
    } else if (m.agent.state === "offline") agentsOffline.push(m.name);
    else agentsNone.push(m.name);

    for (const tool of m.tools) perTool.set(tool, (perTool.get(tool) ?? 0) + 1);
  }

  return {
    total: enrolled.length,
    reporting,
    stale,
    noReport,
    agentsConnected,
    agentsOffline,
    agentsNone,
    managed: { total: managedBy.reduce((sum, m) => sum + m.count, 0), by: managedBy.sort((a, b) => b.count - a.count) },
    tools: [...perTool]
      .map(([tool, machines]) => ({ tool, machines }))
      .sort((a, b) => b.machines - a.machines || a.tool.localeCompare(b.tool)),
  };
}

/** "laptop, mac-mini", or "laptop, mac-mini +2" when the line would get long. */
export function nameList(names: string[], max = 2): string {
  const shown = names.slice(0, max).join(", ");
  return names.length > max ? `${shown} +${names.length - max}` : shown;
}

// --- the scroller ------------------------------------------------------------------------

/** The scroller shows this many cards at a time (owner decision). */
export const CARDS_IN_VIEW = 3;

export type CardRange = {
  /** The first and last card in view, counted from 1 ("1–3 of 5"). */
  from: number;
  to: number;
  hasPrevious: boolean;
  hasNext: boolean;
};

/**
 * Which cards a row scrolled to `scrollLeft` shows, where `step` is the distance from one card to
 * the next (a card and its gap). Scroll-snap leaves the row on a card, so the position is rounded.
 * A row that is not laid out yet (step 0) shows the first page.
 */
export function visibleRange(scrollLeft: number, step: number, total: number): CardRange {
  const lastFirst = Math.max(0, total - CARDS_IN_VIEW);
  const first = step > 0 ? Math.min(lastFirst, Math.max(0, Math.round(scrollLeft / step))) : 0;
  const last = Math.min(total, first + CARDS_IN_VIEW);
  return { from: total === 0 ? 0 : first + 1, to: last, hasPrevious: first > 0, hasNext: last < total };
}

/** The card (counted from 0) the row should scroll to for Previous / Next: a page of three, never past the end. */
export function pageTarget(range: CardRange, direction: "previous" | "next", total: number): number {
  const first = range.from - 1;
  return direction === "next"
    ? Math.min(first + CARDS_IN_VIEW, Math.max(0, total - CARDS_IN_VIEW))
    : Math.max(0, first - CARDS_IN_VIEW);
}

// --- Add machine -------------------------------------------------------------------------

export const enrollmentKey = (enrollmentId: string) => ["enrollments", enrollmentId] as const;

/** How often the open "Add machine" window asks whether the machine has reported. */
const ENROLLMENT_POLL_MS = 3_000;

/** Where an enrollment is, as the dialog's steps see it. */
export type EnrollmentPhase = "waiting" | "registered" | "reported" | "expired";

/**
 * "waiting": the command has not run. "registered": it ran and the machine exists, but has not
 * reported. "reported": the first report arrived. "expired": the command ran out unused.
 */
export function enrollmentPhase(
  status: EnrollmentStatus | undefined,
  expiresAt: string,
  now: number,
): EnrollmentPhase {
  if (status?.machine?.last_seen_at) return "reported";
  if (status?.machine || status?.used_at) return "registered";
  return Date.parse(expiresAt) <= now ? "expired" : "waiting";
}

/** The enrollment's status, polled until its machine has reported or the command has run out. */
export function useEnrollment(enrollmentId: string | undefined) {
  return useQuery({
    queryKey: enrollmentKey(enrollmentId ?? ""),
    queryFn: enrollmentId === undefined ? skipToken : () => api.enrollment(enrollmentId),
    refetchInterval: (query) => {
      const status = query.state.data;
      if (!status) return ENROLLMENT_POLL_MS;
      const done = status.machine?.last_seen_at || (!status.used_at && Date.parse(status.expires_at) <= Date.now());
      return done ? false : ENROLLMENT_POLL_MS;
    },
  });
}
