import type { ReactNode } from "react";
import { IconChip } from "./IconChip";
import { cx, type Tone } from "./tones";

/**
 * The head of a section card: an icon chip in the section's meaning (the signal for
 * "needs you", a status or section hue), the title as a heading, a one-line caption
 * and an `end` slot (a big count, tabs, actions).
 */
export function SectionHeader({
  tone = "accent",
  size = "md",
  title,
  caption,
  icon,
  end,
  level = 2,
  id,
}: {
  tone?: Tone;
  size?: "md" | "sm";
  title: string;
  caption?: string;
  icon?: ReactNode;
  end?: ReactNode;
  /** The heading level of the title: 2 for a card of a page, 3 inside another section. */
  level?: 2 | 3 | 4;
  /** The id of the title, for a card's `aria-labelledby`. */
  id?: string;
}) {
  const Heading = `h${level}` as "h2" | "h3" | "h4";
  return (
    <div className={cx("ui-section-header", "ui-hue")} data-tone={tone} data-size={size}>
      {icon && (
        <IconChip tone={tone} size={size === "sm" ? "sm" : "md"}>
          {icon}
        </IconChip>
      )}
      <div className="ui-section-header-text">
        <Heading id={id} className="ui-section-header-title">
          {title}
        </Heading>
        {caption && <p className="ui-section-header-caption">{caption}</p>}
      </div>
      {end && <div className="ui-section-header-end">{end}</div>}
    </div>
  );
}

/** A big count for a SectionHeader's `end` slot, in the section's hue. */
export function SectionCount({ children }: { children: ReactNode }) {
  return <span className="ui-section-header-count">{children}</span>;
}
