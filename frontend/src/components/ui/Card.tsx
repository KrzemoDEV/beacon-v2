import type { HTMLAttributes, Ref } from "react";
import { cx } from "./tones";

/**
 * A surface: tone separates it from the page, no border. Padding is 20 px; with `flush`
 * there is none, for a card that opens with a SectionHeader and holds full-width rows.
 * Give it an accessible name (`aria-labelledby` the SectionHeader's title) when it is
 * a region of the page: it is then a `section`. `ref` reaches the element, so a card can be
 * the focus target of a panel (`as="aside"`, `tabIndex={-1}`) without a wrapper.
 */
export function Card({
  as: Tag = "div",
  flush = false,
  className,
  ref,
  ...rest
}: HTMLAttributes<HTMLElement> & {
  as?: "div" | "section" | "article" | "aside";
  flush?: boolean;
  ref?: Ref<HTMLElement>;
}) {
  // The four tags are all HTMLElements; the types narrow `ref` to the first of them (div).
  return <Tag {...rest} ref={ref as Ref<HTMLDivElement>} className={cx("ui-card", className)} data-flush={flush || undefined} />;
}
