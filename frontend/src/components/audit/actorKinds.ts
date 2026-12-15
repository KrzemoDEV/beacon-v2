import type { ActorKind } from "../../api/audit";

/** The chips of the audit log: what a person means by "who did it", not the stored words. */
export type ActorGroup = "human" | "ai" | "session" | "machine" | "kb" | "system";

/** The chips in the order the page shows them, with the word on each. */
export const ACTOR_GROUPS: readonly { id: ActorGroup; label: string }[] = [
  { id: "human", label: "Human" },
  { id: "ai", label: "AI" },
  { id: "session", label: "Session" },
  { id: "machine", label: "Machine" },
  { id: "kb", label: "KB" },
  { id: "system", label: "System" },
];

// The one mapping from a stored kind to its chip. A `Record` over the generated `ActorKind`:
// a kind added to the backend is a compile error here until it is given a chip.
// AI is the orchestrator and the policy engine; Machine also covers the agent's connection.
const GROUP_OF: Record<ActorKind, ActorGroup> = {
  human: "human",
  orchestrator: "ai",
  policy: "ai",
  session: "session",
  machine: "machine",
  agent_conn: "machine",
  kb: "kb",
  system: "system",
};

/**
 * The chip of a stored actor kind, or "other" for a word this panel does not know (an old
 * row, a backend ahead of the panel): such a row is still shown, in grey, under its own word.
 */
export function actorGroup(kind: string): ActorGroup | "other" {
  // `Object.hasOwn`: "constructor" or "toString" are not kinds.
  return Object.hasOwn(GROUP_OF, kind) ? GROUP_OF[kind as ActorKind] : "other";
}

/** The stored kinds a chip filters on: what goes in `actor_kind=`. */
export function kindsOf(group: ActorGroup): ActorKind[] {
  return (Object.keys(GROUP_OF) as ActorKind[]).filter((kind) => GROUP_OF[kind] === group);
}
