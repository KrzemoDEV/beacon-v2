import type { ComponentType } from "react";
import { Link } from "react-router";
import { formatCount, type Tone } from "../ui";

/** A count beside a page: what it counts is said in words for a screen reader. */
export type NavBadge = { count: number; label: string; accent: boolean };

/**
 * A sidebar link: an icon chip, the label and, when something is waiting, a count. It rests in
 * neutral grey; only the current page takes its section hue and the accent bar. `current` comes
 * from the shell (`pageHeading`), not from the link's own path match, so a page below a section
 * keeps it lit and a path outside the navigation lights nothing.
 */
export function NavItem({
  to,
  label,
  icon: Icon,
  tone,
  current,
  badge,
}: {
  to: string;
  label: string;
  icon: ComponentType;
  tone: Tone;
  current: boolean;
  badge?: NavBadge;
}) {
  return (
    <Link
      to={to}
      className="app-nav-item ui-hue"
      data-tone={tone}
      data-badge={badge?.accent ? "accent" : undefined}
      aria-current={current ? "page" : undefined}
    >
      <span className="app-nav-icon">
        <Icon />
      </span>
      <span className="app-nav-label">{label}</span>
      {badge && (
        <>
          {/* A space between the label and the count keeps the link's name "Sessions 2 need you"; the flex layout does not draw it. */}{" "}
          <span className="app-nav-count">
            {formatCount(badge.count)}
            <span className="visually-hidden"> {badge.label}</span>
          </span>
        </>
      )}
    </Link>
  );
}
