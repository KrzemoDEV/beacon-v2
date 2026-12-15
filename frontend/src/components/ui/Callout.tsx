import type { ReactNode } from "react";
import type { StatusTone } from "./tones";

/**
 * What the page wants from you right now, in the hue of its meaning: a session waiting
 * for permission (waiting), a failure (error), a task to judge (accent). A tinted card
 * with a bar on the left, an optional icon, a title, the body and actions.
 *
 * The tone has no default: what the page wants is always a decision (the guide's Callout
 * states: waiting, error, done, idle, working, accent).
 *
 * It is a plain block, not an alert: a screen reader meets it in reading order. Pass
 * `alert` only when it appears after something the person did (a failed save), so
 * it is announced at once.
 *
 * The title is plain text. Give `level` (2 to 4) when it is a heading of the page's outline
 * (a callout that opens a section), so a screen reader can jump to it.
 */
export function Callout({
  tone,
  title,
  icon,
  extra,
  actions,
  alert = false,
  level,
  compact = false,
  children,
}: {
  tone: StatusTone | "accent";
  title: string;
  icon?: ReactNode;
  /** A quieter line under the body (what to do, the failed output). */
  extra?: ReactNode;
  actions?: ReactNode;
  alert?: boolean;
  /** Draws the title as a heading of this level (2 to 4); without it the title is not a heading. */
  level?: 2 | 3 | 4;
  /**
   * One line: the title, the body (cut with an ellipsis), the `extra` as a quiet count and the
   * `actions` at the end, for a callout that sits above a long list (a collapsed review summary).
   * The icon is dropped. On a phone the body wraps under the title and the actions.
   */
  compact?: boolean;
  /** The body: what is wanted, in a sentence or two (any block content). */
  children?: ReactNode;
}) {
  const Title = level ? (`h${level}` as "h2" | "h3" | "h4") : "span";
  return (
    <section className="ui-callout ui-hue" data-tone={tone} data-compact={compact || undefined} role={alert ? "alert" : undefined}>
      <div className="ui-callout-head">
        {icon && (
          <span className="ui-callout-icon" aria-hidden="true">
            {icon}
          </span>
        )}
        <Title className="ui-callout-title">{title}</Title>
      </div>
      {children && <div className="ui-callout-body">{children}</div>}
      {extra && <div className="ui-callout-extra">{extra}</div>}
      {actions && <div className="ui-callout-actions">{actions}</div>}
    </section>
  );
}
