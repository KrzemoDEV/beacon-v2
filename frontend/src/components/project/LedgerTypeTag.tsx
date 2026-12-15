import type { LedgerType } from "../../api/ledger";
import { Tag } from "../ui";
import { type TypeFamily, typeFamily } from "./ledgerView";

const TONE = { decisions: "projects", questions: "chat", findings: "sessions", handoffs: "tasks", bookkeeping: "neutral" } as const satisfies Record<TypeFamily, string>;

/**
 * The type of an entry as a tag: small capitals with a square marker (the status lamps are round), in
 * the hue of its family. Decisions and conventions, questions and answers, findings and handoffs each
 * have one; status, checkpoint and retraction are bookkeeping and stay neutral. The word is always there.
 */
export function LedgerTypeTag({ type }: { type: LedgerType }) {
  return (
    <Tag caps dot tone={TONE[typeFamily(type)]}>
      {type}
    </Tag>
  );
}
