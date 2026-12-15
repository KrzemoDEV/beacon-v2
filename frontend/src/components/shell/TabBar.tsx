import type { ComponentType } from "react";
import { Link } from "react-router";
import { TAB_ITEMS } from "../../navigation";
import { GridIcon } from "../icons";
import { formatCount } from "../ui";
import type { NavBadge } from "./NavItem";

function TabContent({ icon: Icon, label, badge }: { icon: ComponentType; label: string; badge?: NavBadge }) {
  return (
    <>
      <span className="app-tab-icon">
        <Icon />
      </span>
      <span className="app-tab-label">{label}</span>
      {/* After the label, so the link reads "Sessions 3 need you"; the styles draw the count over the icon. */}
      {badge && (
        <span className="app-tab-count">
          {formatCount(badge.count)}
          <span className="visually-hidden"> {badge.label}</span>
        </span>
      )}
    </>
  );
}

/**
 * The phone's bottom bar, pinned to the edge of the screen: the pages used from a pocket and
 * More, each a 44 px target at least. It slides away while the page scrolls down (`hidden`, see
 * `useHidingTabBar`) and is then inert, so a keyboard or a screen reader never lands on a bar
 * that is out of sight; focusing into it shows it again.
 *
 * More opens the sheet. It is the lit tab while the sheet is open, and while the current page is
 * one that only the sheet links to (`moreCurrent`).
 */
export function PhoneTabBar({
  badges,
  current,
  hidden,
  onReveal,
  moreOpen,
  moreCurrent,
  onMore,
}: {
  badges: Partial<Record<string, NavBadge>>;
  /** The path of the page that is open. */
  current: string | null;
  hidden: boolean;
  onReveal: () => void;
  moreOpen: boolean;
  moreCurrent: boolean;
  onMore: () => void;
}) {
  return (
    <nav
      className="app-tabbar"
      aria-label="Main"
      data-state={hidden ? "hidden" : "shown"}
      inert={hidden}
      onFocus={onReveal}
    >
      {TAB_ITEMS.map(({ to, label, icon, tone }) => (
        <Link
          key={to}
          to={to}
          className="app-tab ui-hue"
          data-tone={tone}
          data-badge={badges[to]?.accent ? "accent" : undefined}
          aria-current={to === current ? "page" : undefined}
        >
          <TabContent icon={icon} label={label} badge={badges[to]} />
        </Link>
      ))}
      <button
        type="button"
        className="app-tab ui-hue"
        data-tone="neutral"
        data-state={moreOpen || moreCurrent ? "active" : undefined}
        aria-haspopup="dialog"
        aria-expanded={moreOpen}
        onClick={onMore}
      >
        <TabContent icon={GridIcon} label="More" />
      </button>
    </nav>
  );
}
