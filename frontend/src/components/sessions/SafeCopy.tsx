import { CopyButton } from "../CopyButton";

/** C0 and C1 controls, DEL and the Unicode line separators: what a terminal acts on, or a line break that a table cell shows as a space. */
function isControl(code: number): boolean {
  return code <= 0x1f || (code >= 0x7f && code <= 0x9f) || code === 0x2028 || code === 0x2029;
}

/** True when `value` holds a character a terminal would act on (a newline runs the line before it). */
export function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    if (isControl(value.charCodeAt(i))) return true;
  }
  return false;
}

/** The value with every control character written out (`\n`, `\u001b`), so what it holds can be read. */
export function escapeControls(value: string): string {
  let out = "";
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (!isControl(code)) out += char;
    else if (char === "\n") out += "\\n";
    else if (char === "\r") out += "\\r";
    else if (char === "\t") out += "\\t";
    else out += `\\u${code.toString(16).padStart(4, "0")}`;
  }
  return out;
}

/**
 * What to show for a value a session reported (a directory, a commit, an ID): itself, or, when it
 * holds control characters, the same with them written out.
 */
export function readable(value: string): string {
  return hasControlChars(value) ? escapeControls(value) : value;
}

/**
 * A Copy button for a value that is pasted into a terminal or an agent's chat. The value came from
 * a session, so it may hold a newline and a command after it: such a value is not offered for
 * copying, and a short warning takes the button's place (show the value with `readable`).
 */
export function SafeCopyButton({ value, what, text }: { value: string; what: string; text?: string }) {
  if (hasControlChars(value)) {
    return (
      <span className="sess-unsafe" role="note">
        Contains control characters: not copyable
        <span className="visually-hidden"> ({what})</span>
      </span>
    );
  }
  return <CopyButton value={value} what={what} text={text} />;
}
