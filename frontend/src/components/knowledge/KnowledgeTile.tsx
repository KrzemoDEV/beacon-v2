import { useId, type ReactNode } from "react";
import { Link, type To } from "react-router";
import { IconChip, type Tone } from "../ui";

/**
 * One count tile of the Knowledge tab: a kicker (a link to where the things are listed, when there
 * is such a page), a tinted icon and the content. It is a labelled group, so a screen reader says
 * what the numbers belong to. The look is that of `KpiTile`; this one takes a link in its label and
 * any content (a ring, a bar chart), which `KpiTile` does not.
 */
export function KnowledgeTile({
  label,
  to,
  tone,
  icon,
  children,
}: {
  label: string;
  to?: To;
  tone: Tone;
  icon: ReactNode;
  children: ReactNode;
}) {
  const labelId = useId();
  return (
    <section className="pk-tile" aria-labelledby={labelId}>
      <div className="pk-tile-head">
        <h3 id={labelId} className="pk-tile-label">
          {to ? <Link to={to}>{label}</Link> : label}
        </h3>
        <IconChip tone={tone} size="sm">
          {icon}
        </IconChip>
      </div>
      {children}
    </section>
  );
}
