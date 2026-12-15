import type { ReactNode } from "react";
import { cx, type SectionTone, type StatusTone } from "./tones";

/**
 * A small labelled fact on a card: a project, a PR, a priority, attempts. Neutral by
 * default; a hue only when it means something (priority 2 = waiting, PR merged = done).
 * The label is always words.
 *
 * `caps` is the type tag of the design (small capitals, tracked, tinted in its hue) for a closed family of
 * kinds (a ledger entry's type); `dot` adds the square marker of such a tag. Use the section hues
 * for a family, always with the word.
 *
 * A tag may shrink: in a narrow place a long label (a model name) is cut with an ellipsis while the
 * icon keeps its size. Pass the full text as `title` so it stays reachable.
 */
export function Tag({
  tone = "neutral",
  mono = false,
  caps = false,
  dot = false,
  icon,
  title,
  children,
}: {
  tone?: StatusTone | "neutral" | SectionTone;
  mono?: boolean;
  caps?: boolean;
  /** A square marker in the tag's hue (not round: the status lamps are). */
  dot?: boolean;
  icon?: ReactNode;
  /** The full text, for a label that may be cut. */
  title?: string;
  children: ReactNode;
}) {
  return (
    <span className={cx("ui-tag", "ui-hue")} data-tone={tone} data-mono={mono || undefined} data-caps={caps || undefined} title={title}>
      {dot && <span className="ui-tag-dot" aria-hidden="true" />}
      {icon && (
        <span className="ui-tag-icon" aria-hidden="true">
          {icon}
        </span>
      )}
      <span className="ui-tag-text">{children}</span>
    </span>
  );
}
