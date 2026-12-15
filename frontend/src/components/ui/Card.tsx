import type { HTMLAttributes } from "react";
import { cx } from "./tones";

/**
 * A surface: tone separates it from the page, no border. Padding is 20 px; with `flush`
 * there is none, for a card that opens with a SectionHeader and holds full-width rows.
 * Give it an accessible name (`aria-labelledby` the SectionHeader's title) when it is
 * a region of the page: it is then a `section`.
 */
export function Card({
  as: Tag = "div",
  flush = false,
  className,
  ...rest
}: HTMLAttributes<HTMLElement> & { as?: "div" | "section" | "article" | "aside"; flush?: boolean }) {
  return <Tag {...rest} className={cx("ui-card", className)} data-flush={flush || undefined} />;
}
