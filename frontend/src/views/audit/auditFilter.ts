import type { AuditCounts, AuditFilter, AuditOutcome } from "../../api/audit";
import { ACTOR_GROUPS, kindsOf, type ActorGroup } from "../../components/audit/actorKinds";
import type { Tone } from "../../components/ui";

/** The outcome tabs. Denied and refused are both "no", so they share a tab. */
export type OutcomeTab = "all" | "errors" | "denied" | "ok";

export const OUTCOME_TABS: readonly {
  value: OutcomeTab;
  label: string;
  tone: Tone;
  outcomes: readonly AuditOutcome[];
}[] = [
  { value: "all", label: "All", tone: "neutral", outcomes: [] },
  { value: "errors", label: "Errors", tone: "error", outcomes: ["error"] },
  { value: "denied", label: "Denied", tone: "waiting", outcomes: ["denied", "refused"] },
  { value: "ok", label: "OK", tone: "done", outcomes: ["ok"] },
];

/** What the person chose: one outcome tab and any number of actor chips (none = anyone). */
export type AuditSelection = { tab: OutcomeTab; groups: readonly ActorGroup[] };

const TAB_VALUES = OUTCOME_TABS.map((tab) => tab.value);

/** The selection in the address (`?outcome=errors&actor=human&actor=ai`); what it does not know is ignored. */
export function readSelection(params: URLSearchParams): AuditSelection {
  const outcome = params.get("outcome");
  const tab = TAB_VALUES.find((value) => value === outcome) ?? "all";
  const chosen = params.getAll("actor");
  return { tab, groups: ACTOR_GROUPS.map((group) => group.id).filter((id) => chosen.includes(id)) };
}

/** `params` with the selection written into it; the default selection writes nothing. */
export function writeSelection(params: URLSearchParams, selection: AuditSelection): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("outcome");
  next.delete("actor");
  if (selection.tab !== "all") next.set("outcome", selection.tab);
  // In the page's order, so the same selection is always the same address.
  for (const group of ACTOR_GROUPS) {
    if (selection.groups.includes(group.id)) next.append("actor", group.id);
  }
  return next;
}

/** The words the server filters on. */
export function toFilter(selection: AuditSelection): AuditFilter {
  const tab = OUTCOME_TABS.find((candidate) => candidate.value === selection.tab);
  return {
    outcomes: tab?.outcomes ?? [],
    kinds: ACTOR_GROUPS.filter((group) => selection.groups.includes(group.id)).flatMap((group) =>
      kindsOf(group.id),
    ),
  };
}

/** The count on each tab: what picking it would show under the chosen chips. */
export function outcomeCounts(counts: AuditCounts): Record<OutcomeTab, number> {
  const by = counts.by_outcome;
  return {
    all: Object.values(by).reduce((sum, n) => sum + n, 0),
    errors: by.error ?? 0,
    denied: (by.denied ?? 0) + (by.refused ?? 0),
    ok: by.ok ?? 0,
  };
}

/** The count on each chip: what picking it would show under the chosen tab. */
export function actorCounts(counts: AuditCounts): Record<ActorGroup, number> {
  const sum = (group: ActorGroup) => kindsOf(group).reduce((total, kind) => total + (counts.by_actor_kind[kind] ?? 0), 0);
  return Object.fromEntries(ACTOR_GROUPS.map((group) => [group.id, sum(group.id)])) as Record<ActorGroup, number>;
}
