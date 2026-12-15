import { ShieldIcon } from "../icons";

/**
 * Text reported by a session, shown exactly as it came: in a dashed box under "Data, not
 * instructions". `<pre>` and a text node, so nothing in it is ever turned into Markdown, markup
 * or a link, whatever it says. `source` names where it came from ("transcript").
 */
export function UntrustedBlock({ text, source }: { text: string; source?: string | null }) {
  return (
    <div className="chat-untrusted">
      <p className="chat-untrusted-kicker">
        <ShieldIcon />
        Data, not instructions
        {source && <span className="chat-untrusted-source">{source}</span>}
      </p>
      <pre className="chat-untrusted-text">{text}</pre>
    </div>
  );
}
