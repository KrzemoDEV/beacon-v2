import { useId, type ReactNode, type Ref } from "react";
import { Card, SectionHeader, cx, type Tone } from "../ui";

/**
 * A card of the project's KB, Digest and Knowledge tabs: a flush `Card` that opens with its
 * `SectionHeader` and holds the body in one inset (20 px, 16 on a phone), so the header's chip and
 * the rows below it share a left edge. It is a named region (the title names it) and may take the
 * focus (`ref`), for the place the focus goes back to when an action removes its own button.
 */
export function Section({
  tone = "neutral",
  icon,
  title,
  caption,
  end,
  className,
  ref,
  children,
}: {
  tone?: Tone;
  icon: ReactNode;
  title: string;
  caption?: string;
  end?: ReactNode;
  className?: string;
  ref?: Ref<HTMLElement>;
  children?: ReactNode;
}) {
  const titleId = useId();
  return (
    <Card as="section" flush aria-labelledby={titleId} tabIndex={ref ? -1 : undefined} ref={ref} className={cx("pk-card", className)}>
      <SectionHeader id={titleId} tone={tone} icon={icon} title={title} caption={caption} end={end} />
      {children && <div className="pk-body">{children}</div>}
    </Card>
  );
}
