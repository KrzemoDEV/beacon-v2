import { useCallback, useEffect, useRef } from "react";
import { useLocation } from "react-router";
import { BeaconMark, LogOutIcon } from "../icons";
import { Button, formatCount } from "../ui";
import type { PageHeading } from "./pageHeading";
import { ConnectionBadge, SignalBadge } from "./SignalBadge";
import type { Connection } from "./usePanelStream";

/**
 * The page's title: its `h1`, or plain text on a page that draws its own `h1` (a `DetailHeader`),
 * so there is exactly one `h1` per page. It takes focus when the person goes to another page (a
 * change of `focusKey`, never on the first load), and on a page nobody asked for (`focusTitle`:
 * "Page not found"), so a screen reader starts at the title, not at the link that was clicked.
 */
function PageTitle({ heading, text, className }: { heading: PageHeading; text: string; className: string }) {
  const { pathname } = useLocation();
  const element = useRef<HTMLElement | null>(null);
  const setElement = useCallback((el: HTMLElement | null) => {
    element.current = el;
  }, []);
  // The page the title was last seen on. Null on the first load, which must not steal focus
  // (the login's field, a deep link's own control).
  const seen = useRef<string | null>(null);
  useEffect(() => {
    const changedPage = seen.current !== null && seen.current !== heading.focusKey;
    seen.current = heading.focusKey;
    if (changedPage || heading.focusTitle) element.current?.focus();
  }, [pathname, heading.focusKey, heading.focusTitle]);

  const Title = heading.ownsHeading ? "p" : "h1";
  return (
    // -1: focusable by script only; it is not a stop of the tab order.
    <Title ref={setElement} tabIndex={-1} className={className}>
      {text}
    </Title>
  );
}

type HeaderProps = {
  heading: PageHeading;
  connection: Connection;
  /** The element the page's own actions are rendered into (`TopbarActions`). */
  actionsRef: (element: HTMLElement | null) => void;
};

/**
 * The desktop page header: the section as a kicker over the page's title, then the connection,
 * "N need you", the page's one primary action (a slot the page fills) and Log out.
 */
export function PageHeader({
  heading,
  connection,
  alerting,
  onLogOut,
  actionsRef,
}: HeaderProps & { alerting: number; onLogOut: () => void }) {
  return (
    <header className="app-header">
      <div className="app-header-text">
        <p className="app-header-kicker">{heading.kicker}</p>
        <PageTitle heading={heading} text={heading.title} className="app-page-title" />
      </div>
      <div className="app-header-actions">
        <ConnectionBadge connection={connection} />
        {alerting > 0 && (
          <SignalBadge tone="accent" to="/sessions">
            {formatCount(alerting)} need you
          </SignalBadge>
        )}
        <div className="app-header-slot" ref={actionsRef} />
        <Button variant="ghost" icon={<LogOutIcon />} onClick={onLogOut}>
          Log out
        </Button>
      </div>
    </header>
  );
}

/** The phone's top bar: the mark, the page's title, the page's action and the connection. Sticky. */
export function PhoneHeader({ heading, connection, actionsRef }: HeaderProps) {
  return (
    <header className="app-phone-header">
      <span className="app-phone-mark">
        <BeaconMark />
      </span>
      <PageTitle heading={heading} text={heading.phoneTitle} className="app-page-title" />
      <div className="app-phone-end">
        <div className="app-header-slot" ref={actionsRef} />
        <ConnectionBadge connection={connection} />
      </div>
    </header>
  );
}
