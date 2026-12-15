import type { LedgerCounts, LedgerEntry, LedgerType, StatusBucket, TypeCounts } from "../../api/ledger";
import type { SelectItem } from "../ui";

/** The type tabs of the ledger: what each shows, by the entry types the API filters on. */
export const TYPE_TABS = [
  { value: "all", label: "All", types: [] },
  { value: "decisions", label: "Decisions", types: ["decision", "convention"] },
  { value: "questions", label: "Questions", types: ["question", "answer"] },
  { value: "findings", label: "Findings", types: ["finding"] },
  { value: "handoffs", label: "Handoffs", types: ["handoff"] },
  { value: "status", label: "Status", types: ["status"] },
  { value: "checkpoints", label: "Checkpoints", types: ["checkpoint"] },
] as const satisfies readonly { value: string; label: string; types: readonly LedgerType[] }[];

export type TypeTab = (typeof TYPE_TABS)[number]["value"];
export const TYPE_TAB_VALUES: readonly TypeTab[] = TYPE_TABS.map((tab) => tab.value);

/** The status choices: "any" is every entry (decided proposals aside), the rest are the server's buckets. */
export type StatusChoice = "any" | Exclude<StatusBucket, "decided">;
export const STATUS_CHOICES: readonly StatusChoice[] = ["any", "needs_you", "accepted", "rejected", "hidden"];

/** The `types` query value of a tab (empty for All: every type). */
export function typesOf(tab: TypeTab): string {
  return TYPE_TABS.find((t) => t.value === tab)?.types.join(",") ?? "";
}

type Bucket = keyof TypeCounts;

/** One count of the tab's types, summed: the figures of the whole ledger, not of what is loaded. */
export function tabCount(counts: LedgerCounts, tab: TypeTab, bucket: Bucket): number {
  const types = TYPE_TABS.find((t) => t.value === tab)?.types ?? [];
  const wanted = types.length === 0 ? Object.keys(counts.by_type) : types;
  return wanted.reduce((sum, type) => sum + (counts.by_type[type]?.[bucket] ?? 0), 0);
}

function entries(n: number): string {
  return `${n} ${n === 1 ? "entry" : "entries"}`;
}

/** The options of the status select, with the counts of the type tab that is open. */
export function statusOptions(counts: LedgerCounts | undefined, tab: TypeTab): SelectItem[] {
  const count = (bucket: Bucket) => (counts ? tabCount(counts, tab, bucket) : undefined);
  const known = (n: number | undefined, text: (n: number) => string) => (n === undefined ? undefined : text(n));
  const decided = count("decided");
  return [
    {
      value: "any",
      label: "Any status",
      meta: known(count("any_status"), (n) => `${entries(n)}${decided ? " · decided proposals hidden" : ""}`),
    },
    { value: "needs_you", label: "Needs you", tone: "accent", meta: "open proposals", count: count("needs_you") || undefined },
    { value: "accepted", label: "Accepted", tone: "done", meta: known(count("accepted"), entries) },
    { value: "rejected", label: "Rejected", tone: "error", meta: known(count("rejected"), entries) },
    { value: "hidden", label: "Hidden", tone: "stale", meta: known(count("hidden"), (n) => `${n} · retracted or quarantined`) },
  ];
}

/** A proposal a human already gave a verdict on: its verdict is the entry that counts. */
export function isDecidedProposal(entry: LedgerEntry): boolean {
  return entry.status === "proposed" && entry.decided_by_seq !== null;
}

export type TypeFamily = "decisions" | "questions" | "findings" | "handoffs" | "bookkeeping";

/** The hue family of an entry type (decisions and conventions share one, and so on). */
export function typeFamily(type: LedgerType): TypeFamily {
  switch (type) {
    case "decision":
    case "convention":
      return "decisions";
    case "question":
    case "answer":
      return "questions";
    case "finding":
      return "findings";
    case "handoff":
      return "handoffs";
    default:
      return "bookkeeping";
  }
}

/** What the left edge of an entry says: the lamp of the Doop card. */
export type EntryState = "needs" | "accepted" | "rejected" | "retracted" | "quarantined" | "none";

/** `pending`: the proposal waits in its subject's pending slot (what the review queue shows). */
export function entryState(entry: LedgerEntry, pending: boolean): EntryState {
  if (entry.retracted) return "retracted";
  if (entry.quarantined && !pending) return "quarantined";
  if (pending) return "needs";
  if (entry.status === "accepted") return "accepted";
  if (entry.status === "rejected") return "rejected";
  return "none";
}

/** The word beside an entry's lamp; null for an entry with no status (a finding). */
export function statusWord(entry: LedgerEntry, state: EntryState): { tone: "accent" | "done" | "error" | "stale" | "waiting"; label: string } | null {
  switch (state) {
    case "needs":
      return { tone: "accent", label: "needs you" };
    case "accepted":
      return { tone: "done", label: "accepted" };
    case "rejected":
      return { tone: "error", label: "rejected" };
    case "retracted":
      return { tone: "stale", label: "retracted" };
    case "quarantined":
      return { tone: "waiting", label: "quarantined" };
    case "none":
      if (isDecidedProposal(entry)) return { tone: "stale", label: "decided" };
      return entry.status ? { tone: "stale", label: entry.status } : null;
  }
}

/** Who wrote an entry, as the ledger says it: "you" for the panel's user. */
export function writer(entry: Pick<LedgerEntry, "provenance">): string {
  const p = entry.provenance;
  if (p.actor_kind === "human") return "you";
  if (p.actor_kind === "system") return "Beacon";
  return `${p.agent ?? "agent"}${p.machine ? ` on ${p.machine}` : ""}`;
}

/** The ids the cards link to (what an entry supersedes, answers, was derived from or refers to) that are not loaded yet. */
export function missingTargets(entries: readonly LedgerEntry[], limit = 100): string[] {
  const have = new Set(entries.map((entry) => entry.id));
  const wanted = new Set<string>();
  for (const entry of entries) {
    for (const id of [...entry.supersedes, ...entry.derived_from, ...(entry.answers ? [entry.answers] : []), ...entry.refs]) {
      if (!have.has(id)) wanted.add(id);
    }
  }
  // Sorted: the same ids in another order are the same query.
  return [...wanted].sort().slice(0, limit);
}

/** The first line of a summary, cut for a "Retracts #114 The tax service answers 502…" line. */
export function brief(text: string, max = 80): string {
  const line = text.split("\n", 1)[0] ?? "";
  return line.length > max ? `${line.slice(0, max).trimEnd()}…` : line;
}
