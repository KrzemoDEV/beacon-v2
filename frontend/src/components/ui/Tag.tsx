import type { ReactNode } from "react";
import { cx, type StatusTone } from "./tones";

/**
 * A small labelled fact on a card: a project, a PR, a priority, attempts. Neutral by
 * default; a hue only when it means something (priority 2 = waiting, PR merged = done).
 * The label is always words.
 *
 * A tag may shrink: in a narrow place a long label (a model name) is cut with an ellipsis while the
 * icon keeps its size. Pass the full text as `title` so it stays reachable.
 */
export function Tag({
  tone = "neutral",
  mono = false,
  icon,
  title,
  children,
}: {
  tone?: StatusTone | "neutral" | "tasks" | "projects";
  mono?: boolean;
  icon?: ReactNode;
  /** The full text, for a label that may be cut. */
  title?: string;
  children: ReactNode;
}) {
  return (
    <span className={cx("ui-tag", "ui-hue")} data-tone={tone} data-mono={mono || undefined} title={title}>
      {icon && (
        <span className="ui-tag-icon" aria-hidden="true">
          {icon}
        </span>
      )}
      <span className="ui-tag-text">{children}</span>
    </span>
  );
}
