import { commonIndent, hasBidi, readableText, type DiffLine } from "../../reviews";
import { Tag } from "../ui";

const SIGN = { add: "+", del: "-", context: " ", hunk: "", note: "" } as const;

/**
 * A few lines of a diff as verbatim text: the numbers, the sign and the code, never wrapped. The
 * block scrolls sideways inside its own box (a focusable region, so the keyboard can scroll it) and
 * the page never does. A phone shows one number column and drops the indent every line shares.
 *
 * The code is the repository's: it is text in a `code` element, nothing else.
 */
export function CodeSnippet({
  lines,
  label,
  phone,
}: {
  lines: DiffLine[];
  /** What the box is, for its name: "Code at src/app.py, line 12". */
  label: string;
  phone: boolean;
}) {
  const indent = phone ? commonIndent(lines.map((line) => line.text)) : "";
  const last = lines.length - 1;
  return (
    // A box that scrolls must be reachable by keyboard: it is a labelled, focusable region.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="rc-snippet" role="region" aria-label={label} tabIndex={0}>
      <table>
        <tbody>
          {lines.map((line, i) => (
            <tr key={i} data-kind={line.kind} data-target={i === last || undefined}>
              {!phone && <td className="rc-no">{line.oldNo}</td>}
              <td className="rc-no">{phone ? (line.newNo ?? line.oldNo) : line.newNo}</td>
              <td className="rc-sign" aria-hidden="true">
                {SIGN[line.kind]}
              </td>
              <td className="rc-code">
                <code>{readableText(line.text.slice(indent.length))}</code>
                {hasBidi(line.text) && <Tag tone="waiting">bidirectional control characters</Tag>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
