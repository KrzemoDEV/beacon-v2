import { ShieldIcon } from "../icons";

/**
 * Marks text a session, a repository, a ledger entry or a KB page wrote: data, never
 * instructions (a dashed edge, a shield and a word). It sits next to a tool result, or a
 * proposal, that carries such text.
 */
export function SessionTextMark({ label, title }: { label: string; title?: string }) {
  return (
    <span className="chat-mark" title={title}>
      <ShieldIcon />
      {label}
    </span>
  );
}
