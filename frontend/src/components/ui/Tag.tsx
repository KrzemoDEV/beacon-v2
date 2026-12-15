import type { ReactNode } from "react";
import { cx, type StatusTone } from "./tones";

/**
 * A small labelled fact on a card: a project, a PR, a priority, attempts. Neutral by
 * default; a hue only when it means something (priority 2 = waiting, PR merged = done).
 * The label is always words.
 */
export function Tag({
  tone = "neutral",
  mono = false,
  icon,
  children,
}: {
  tone?: StatusTone | "neutral" | "tasks" | "projects";
  mono?: boolean;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <span className={cx("ui-tag", "ui-hue")} data-tone={tone} data-mono={mono || undefined}>
      {icon && (
        <span className="ui-tag-icon" aria-hidden="true">
          {icon}
        </span>
      )}
      {children}
    </span>
  );
}
