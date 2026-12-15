import { type QuarantineFacts, quarantineTail } from "../ledger";
import { ago } from "../sessions";

/**
 * Since when, by whom and why a source is quarantined, from the entry or the chunk that carries it:
 * `Quarantined 3 h ago by you: “leaked a token”.` The reason is text someone typed, so it is shown
 * as text. Nothing when the source is not quarantined.
 */
export function QuarantineNote({ facts, className }: { facts: QuarantineFacts; className?: string }) {
  const at = facts.quarantined_at;
  if (!at) return null;
  return (
    <span className={className}>
      Quarantined <time dateTime={at}>{ago(at)} ago</time>
      {quarantineTail(facts)}
    </span>
  );
}
