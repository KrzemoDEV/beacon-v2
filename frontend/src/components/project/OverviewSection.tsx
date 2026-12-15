import { useId, type ReactNode } from "react";
import { useIsMobile } from "../../useIsMobile";
import { Card, SectionHeader } from "../ui";
import { cx, type Tone } from "../ui";

/**
 * A section of the Overview. On a desktop it is a card with its header inside; on a phone the header
 * (small, with its count) stands on the page and the card holds only the content, as in the frames.
 */
export function OverviewSection({
  tone,
  icon,
  title,
  caption,
  end,
  bare = false,
  bleed = false,
  className,
  children,
}: {
  tone: Tone;
  icon: ReactNode;
  title: string;
  caption: string;
  end?: ReactNode;
  /** On a phone the content stands on the page without a card of its own (a list of cards). */
  bare?: boolean;
  /** The content runs edge to edge in the card (rows with their own padding). */
  bleed?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const phone = useIsMobile();
  const titleId = useId();
  const body = (
    <div className="proj-section-body" data-bleed={bleed || undefined}>
      {children}
    </div>
  );
  if (phone) {
    return (
      <section className={cx("proj-section-phone", className)} aria-labelledby={titleId}>
        <SectionHeader id={titleId} tone={tone} size="sm" icon={icon} title={title} end={end} />
        {bare ? children : <Card flush>{body}</Card>}
      </section>
    );
  }
  return (
    <Card as="section" flush aria-labelledby={titleId} className={className}>
      <SectionHeader id={titleId} tone={tone} icon={icon} title={title} caption={caption} end={end} />
      {body}
    </Card>
  );
}
