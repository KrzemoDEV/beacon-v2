import { useEffect, useRef } from "react";
import { Link, type To } from "react-router";
import { formatCount } from "./formatCount";

export type UnderlineItem = {
  /** Which tab is open: matches `current`. */
  key: string;
  to: To;
  label: string;
  /** A number beside the label; hidden when 0 or missing. */
  count?: number;
  /** `accent` shows the count in the signal colour: it needs you (proposals waiting). */
  tone?: "neutral" | "accent";
};

/**
 * The page tabs of one page (the seven tabs of a project): links, muted at rest, ink and a
 * 3 px yellow bar when open. They are navigation, not a filter: a `nav` with `aria-label`,
 * the open link has `aria-current="page"`.
 *
 * On a phone (`phone`) the strip is full-bleed, scrolls sideways, has 44 px items and
 * scrolls the open tab into view.
 */
export function UnderlineTabs({
  label,
  items,
  current,
  phone = false,
}: {
  /** The nav's accessible name ("Project sections"). */
  label: string;
  items: readonly UnderlineItem[];
  current: string;
  phone?: boolean;
}) {
  const track = useRef<HTMLUListElement>(null);
  const open = useRef<HTMLAnchorElement | null>(null);

  // A strip that scrolls sideways may be showing the wrong end: centre the open tab. Only the strip
  // moves (scrollIntoView would also scroll the page down to tabs below the first screen).
  useEffect(() => {
    if (!phone || !track.current || !open.current) return;
    const strip = track.current.getBoundingClientRect();
    const tab = open.current.getBoundingClientRect();
    track.current.scrollLeft += tab.left + tab.width / 2 - (strip.left + strip.width / 2);
  }, [phone, current]);

  return (
    <nav aria-label={label} className="ui-underline-tabs" data-phone={phone || undefined}>
      <ul ref={track} className="ui-underline-track">
        {items.map((item) => {
          const isOpen = item.key === current;
          return (
            <li key={item.key}>
              <Link
                ref={isOpen ? open : undefined}
                to={item.to}
                className="ui-underline-link"
                data-tone={item.tone ?? "neutral"}
                aria-current={isOpen ? "page" : undefined}
              >
                {item.label}
                {item.count !== undefined && item.count > 0 && <span className="ui-underline-count">{formatCount(item.count)}</span>}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
