import type { ReactNode } from "react";
import { cx, type Tone } from "./tones";

/**
 * An empty list, page or section: an icon in the section's hue, a sentence that says
 * what is (not) here and what to do, and at most one action. Never "No data" alone.
 *
 * `size="md"` is a centred block in a card (first run, page not found); `"sm"` is one
 * row inside a section (nothing needs you, a filter with no matches).
 *
 * Pass `live` when the state appears after something the person did (a filter that matches
 * nothing): it is then a `status` and is announced. An empty state that is on the page from the
 * start is plain content; a live region that is inserted together with its text is not
 * announced reliably anyway.
 */
export function EmptyState({
  tone = "neutral",
  size = "md",
  title,
  icon,
  actions,
  live = false,
  children,
}: {
  tone?: Tone;
  size?: "md" | "sm";
  title: string;
  icon?: ReactNode;
  actions?: ReactNode;
  live?: boolean;
  /** The sentence under the title: what to do next. */
  children?: ReactNode;
}) {
  return (
    <div className={cx("ui-empty", "ui-hue")} data-tone={tone} data-size={size} role={live ? "status" : undefined}>
      {icon && (
        <span className="ui-empty-icon" aria-hidden="true">
          {icon}
        </span>
      )}
      <div className="ui-empty-text">
        <p className="ui-empty-title">{title}</p>
        {children && <p className="ui-empty-body">{children}</p>}
      </div>
      {actions && <div className="ui-empty-actions">{actions}</div>}
    </div>
  );
}
