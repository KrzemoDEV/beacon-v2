import type { ReactNode } from "react";
import { Card, cx } from "../ui";

/**
 * A titled section of the session pages: a card (`SectionHeader` and a padded body) on a desktop,
 * and on a phone a flat section on the page itself (`flat`), as drawn. The caller makes the
 * `SectionHeader` and gives it `id`; `after` is what runs the full width of the card under the body
 * (a table, a strip). `focusHome` marks the section as a place the focus can return to.
 */
export function SessionSection({
  id,
  flat = false,
  header,
  children,
  after,
  className,
  focusHome = false,
  label,
}: {
  /** The id of the header's title: the section is named by it. */
  id?: string;
  flat?: boolean;
  header?: ReactNode;
  children?: ReactNode;
  after?: ReactNode;
  className?: string;
  focusHome?: boolean;
  /** The section's name when it has no header. */
  label?: string;
}) {
  const focus = focusHome ? { "data-focus-home": true, tabIndex: -1 } : {};
  // A section with no header (the phone's Task) needs the space above its body itself.
  const headless = header ? {} : { "data-headless": true };
  const body = children !== undefined && children !== null && <div className="sess-body">{children}</div>;
  if (flat) {
    return (
      <section className={cx("sess-flat", className)} aria-labelledby={id} aria-label={id ? undefined : label} {...focus} {...headless}>
        {header && <div className="sess-flat-head">{header}</div>}
        {body}
        {after}
      </section>
    );
  }
  return (
    <Card as="section" flush aria-labelledby={id} aria-label={id ? undefined : label} className={cx("sess-section", className)} {...focus} {...headless}>
      {header}
      {body}
      {after}
    </Card>
  );
}
