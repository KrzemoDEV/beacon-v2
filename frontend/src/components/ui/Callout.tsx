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
 */
export function Callout({
  tone,
  title,
  icon,
  extra,
  actions,
  alert = false,
  children,
}: {
  tone: StatusTone | "accent";
  title: string;
  icon?: ReactNode;
  /** A quieter line under the body (what to do, the failed output). */
  extra?: ReactNode;
  actions?: ReactNode;
  alert?: boolean;
  /** The body: what is wanted, in a sentence or two (any block content). */
  children?: ReactNode;
}) {
  return (
    <section className="ui-callout ui-hue" data-tone={tone} role={alert ? "alert" : undefined}>
      <div className="ui-callout-head">
        {icon && (
          <span className="ui-callout-icon" aria-hidden="true">
            {icon}
          </span>
        )}
        <span className="ui-callout-title">{title}</span>
      </div>
      {children && <div className="ui-callout-body">{children}</div>}
      {extra && <div className="ui-callout-extra">{extra}</div>}
      {actions && <div className="ui-callout-actions">{actions}</div>}
    </section>
  );
}
