import type { AuditRow } from "../../api/audit";

// Pure formatting and grouping for the audit log (tested in auditFormat.test.ts).
// The panel's text is English; en-GB gives a 24-hour clock and "10 Dec".

const clock = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const dateWithYear = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const dayName = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });

/** The reader's calendar day as a whole number: equal for two moments of one local day, 1 apart for neighbours (UTC has no DST gap). */
function dayNumber(when: Date): number {
  return Date.UTC(when.getFullYear(), when.getMonth(), when.getDate()) / 86_400_000;
}

type Day = "today" | "yesterday" | "earlier";

function dayOf(when: Date, now: Date): Day {
  const ago = dayNumber(now) - dayNumber(when);
  // A row a little ahead of this clock (the server's is not the browser's) is still today.
  return ago <= 0 ? "today" : ago === 1 ? "yesterday" : "earlier";
}

/** "Sun 13 Dec". The parts are joined by hand: en-GB's own comma after the weekday varies by engine. */
function weekdayAndDate(when: Date): string {
  const part = (type: string) => dayName.formatToParts(when).find((p) => p.type === type)?.value ?? "";
  return `${part("weekday")} ${part("day")} ${part("month")}`;
}

const stamp = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

/** "15 Dec 2026, 11:19:13": the whole time of an entry, for its tooltip and its opened values. */
export function formatStamp(iso: string): string {
  const when = new Date(iso);
  return Number.isNaN(when.getTime()) ? iso : stamp.format(when);
}

/** "19 Nov", and the year when it is not this one. */
export function formatShortDate(iso: string, now: Date): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  return (when.getFullYear() === now.getFullYear() ? date : dateWithYear).format(when);
}

/**
 * The time column: a clock with seconds for today and yesterday (the heading above says which),
 * a date for anything older. The full stamp is in the cell's tooltip.
 */
export function formatLogTime(iso: string, now: Date): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  return dayOf(when, now) === "earlier" ? formatShortDate(iso, now) : clock.format(when);
}

export type DayGroup = { key: Day; label: string; rows: AuditRow[] };

/** The rows under "Today · Sun 13 Dec", "Yesterday · Sat 12 Dec" and "Earlier"; empty groups are left out. */
export function groupByDay(rows: readonly AuditRow[], now: Date): DayGroup[] {
  const groups = new Map<Day, DayGroup>();
  const labels: Record<Day, (when: Date) => string> = {
    today: (when) => `Today · ${weekdayAndDate(when)}`,
    yesterday: (when) => `Yesterday · ${weekdayAndDate(when)}`,
    earlier: () => "Earlier",
  };
  for (const row of rows) {
    const when = new Date(row.at);
    const key = dayOf(when, now);
    const group = groups.get(key) ?? { key, label: labels[key](when), rows: [] };
    group.rows.push(row);
    groups.set(key, group);
  }
  // Today, then yesterday, then earlier, whatever order the rows came in.
  return (["today", "yesterday", "earlier"] as const).flatMap((key) => groups.get(key) ?? []);
}

// What a target is, by the part of the action before the dot ("task.create" acts on a task). The
// server stores the bare id; the panel names its type. Only prefixes whose target is always the
// same kind are here; an action that acts on something else is listed by its full name first.
const TARGET_OF_ACTION: Record<string, string> = {
  "machine.enrollment_create": "enrollment",
  "ledger.partitions_drop": "project",
  "task.spec_edit": "spec",
  "review.consult": "pull",
  "review.merge": "pull",
  "review.start": "pull",
  "review.result": "run",
  "review.finding": "finding",
  // Before reviews ran on machines.
  "review.model_run": "run",
  "review.comment": "comment",
  "agent.connect": "machine",
  "agent.superseded": "machine",
};
const TARGET_OF_PREFIX: Record<string, string> = {
  task: "task",
  session: "session",
  mcp: "session",
  ingest: "session",
  proposal: "proposal",
  project: "project",
  kb: "kb",
  machine: "machine",
  // agent.dispatch, .result, .expired ... name the agent action they are about.
  agent: "action",
  policy: "action",
  review: "review",
  // The address that tried to log in.
  auth: "client",
};

// The few actions that store a target which already names its type, and the one shape each may
// have. Only these pass a target through: the type is never decided by the target's own text, which
// can be free text (a session's id is whatever the reporter called it).
const PRETYPED: Record<string, RegExp> = { "kb.resolve": /^adr-request:\d+$/ };

/** The entry of a table, but not what every object inherits ("constructor"). */
function own(table: Record<string, string>, key: string): string | undefined {
  return Object.hasOwn(table, key) ? table[key] : undefined;
}

/** `task:t-1049` for ("task.create", "t-1049"); the target as it is when its type is not known. */
export function typedTarget(action: string, target: string | null): string | null {
  if (!target) return null;
  if (Object.hasOwn(PRETYPED, action) && PRETYPED[action].test(target)) return target;
  const prefix = action.split(".")[0];
  const type = own(TARGET_OF_ACTION, action) ?? own(TARGET_OF_PREFIX, prefix);
  return type ? `${type}:${target}` : target;
}
