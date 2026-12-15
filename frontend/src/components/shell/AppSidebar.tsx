import { NAV } from "../../navigation";
import { BeaconMark } from "../icons";
import { NavItem, type NavBadge } from "./NavItem";
import { SystemStatus } from "./SystemStatus";
import type { Connection } from "./usePanelStream";

/**
 * The desktop sidebar (256 px): the brand, the pages in their groups with their counts, and the
 * system status at the foot. `badges` is keyed by the page's path, `current` is the path of the
 * page that is open (none on a path outside the navigation). The page's `h1` is in the page
 * header, not here: the brand is a name, not a heading.
 */
export function AppSidebar({
  badges,
  current,
  connection,
}: {
  badges: Partial<Record<string, NavBadge>>;
  current: string | null;
  connection: Connection;
}) {
  return (
    <div className="app-sidebar">
      <div className="app-brand">
        <span className="app-brand-mark">
          <BeaconMark />
        </span>
        <div>
          <p className="app-brand-name">Beacon</p>
          <p className="app-brand-sub">Control room</p>
        </div>
      </div>
      <nav className="app-nav" aria-label="Main">
        {NAV.map(({ group, items }) => (
          <div key={group}>
            <p className="app-nav-group" id={`nav-${group.toLowerCase()}`}>
              {group}
            </p>
            <ul className="app-nav-list" aria-labelledby={`nav-${group.toLowerCase()}`}>
              {items.map(({ to, label, icon, tone }) => (
                <li key={to}>
                  <NavItem to={to} label={label} icon={icon} tone={tone} current={to === current} badge={badges[to]} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <SystemStatus connection={connection} />
    </div>
  );
}
