import type { Policy } from "../../api/chat";

/** The three policies in the order the control draws them, each with the word the panel shows. */
export const POLICIES: readonly { value: Policy; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "confirm", label: "Confirm" },
  { value: "deny", label: "Deny" },
];

export function policyLabel(policy: Policy): string {
  return POLICIES.find((p) => p.value === policy)?.label ?? policy;
}
