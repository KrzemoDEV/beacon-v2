import type { ReactNode, Ref } from "react";
import { cx } from "../ui";

/**
 * One document of the KB (an ADR, a canonical page, an ADR request): an icon, the title, the path
 * in mono, a status and an action at the end. `layout="stack"` (a phone) puts the status under the
 * words and keeps the action at the right. The title and path come from the KB or a ledger entry:
 * they are text, wrapped anywhere so a long one never widens the card.
 */
export function DocRow({
  icon,
  title,
  detail,
  mono = true,
  status,
  end,
  dim = false,
  stack = false,
  label,
  error,
  ref,
}: {
  icon: ReactNode;
  title: ReactNode;
  /** The line under the title: a path or a note. */
  detail?: ReactNode;
  /** The detail is a path or an error (mono); a sentence is not. */
  mono?: boolean;
  status?: ReactNode;
  end?: ReactNode;
  dim?: boolean;
  stack?: boolean;
  /** Names the row and makes it a place the focus can be sent to (when an action removes its own button). */
  label?: string;
  /** What the last action on this document answered, when it was refused. */
  error?: string | null;
  ref?: Ref<HTMLLIElement>;
}) {
  return (
    <li
      ref={ref}
      className="pk-doc"
      data-dim={dim || undefined}
      data-layout={stack ? "stack" : "row"}
      aria-label={label}
      tabIndex={label ? -1 : undefined}
    >
      <span className="pk-doc-icon" aria-hidden="true">
        {icon}
      </span>
      <div className="pk-doc-text">
        <span className="pk-doc-title">{title}</span>
        {detail && <span className={cx("pk-doc-detail", mono && "pk-mono")}>{detail}</span>}
        {stack && status && <span className="pk-doc-status">{status}</span>}
        {error && (
          <span role="alert" className="pk-error">
            {error}
          </span>
        )}
      </div>
      {!stack && status && <span className="pk-doc-status">{status}</span>}
      {end && <span className="pk-doc-end">{end}</span>}
    </li>
  );
}
