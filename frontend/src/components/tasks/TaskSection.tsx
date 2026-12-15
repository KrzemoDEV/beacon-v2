import type { ReactNode } from "react";
import { Card, SectionHeader, cx, type Tone } from "../ui";

/**
 * A titled section of the task page: a card on a desktop (a `SectionHeader`, then the body inset like
 * it) and, on a phone, a flat section on the page itself with a small heading, as drawn. The section
 * is named by its heading, so a screen reader can jump to it.
 */
export function TaskSection({
  id,
  tone,
  icon,
  title,
  caption,
  end,
  flat,
  className,
  children,
}: {
  /** The id of the heading: the section is named by it. */
  id: string;
  tone: Tone;
  icon: ReactNode;
  title: string;
  caption?: string;
  /** A count or an action at the end of the heading. */
  end?: ReactNode;
  flat: boolean;
  className?: string;
  children: ReactNode;
}) {
  const header = <SectionHeader id={id} tone={tone} icon={icon} title={title} caption={caption} end={end} size={flat ? "sm" : "md"} />;
  if (flat) {
    return (
      <section className={cx("tk-section", "tk-section-flat", className)} aria-labelledby={id}>
        {header}
        <div className="tk-section-body">{children}</div>
      </section>
    );
  }
  return (
    <Card as="section" flush className={cx("tk-section", className)} aria-labelledby={id}>
      {header}
      <div className="tk-section-body">{children}</div>
    </Card>
  );
}
