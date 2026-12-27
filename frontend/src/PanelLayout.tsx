import { Suspense, useEffect, useRef, useState, type MouseEvent } from "react";
import { Outlet, useLocation, useMatches } from "react-router";
import { api } from "./api/client";
import { AnswerReadyNotice } from "./components/shell/AnswerReadyNotice";
import { AppSidebar } from "./components/shell/AppSidebar";
import { MoreSheet } from "./components/shell/MoreSheet";
import { PageHeader, PhoneHeader } from "./components/shell/PageHeader";
import { PhoneTabBar } from "./components/shell/TabBar";
import { ReconnectingNotice } from "./components/shell/ReconnectingNotice";
import { pageHeading, panelHandle } from "./components/shell/pageHeading";
import { PageTitleContext } from "./components/shell/pageTitle";
import { useHidingTabBar } from "./components/shell/tabBarVisibility";
import { useAnswersReady } from "./components/shell/useAnswersReady";
import { useNavBadges } from "./components/shell/useNavBadges";
import { usePanelStream, type Connection } from "./components/shell/usePanelStream";
import { TopbarSlotContext } from "./components/TopbarActions";
import { Skeleton } from "./components/ui";
import { useLedgerHealth } from "./ledger";
import { MORE_ITEMS } from "./navigation";
import { useIsMobile } from "./useIsMobile";

/** What the layout hands to the page below it (read with `useOutletContext`). */
export type PanelContext = {
  connection: Connection;
  /** True while the pointer is over the board table: rows then update in place. */
  pointerOverTable: { current: boolean };
  /** The conversations whose answer finished while they were not on screen. */
  answersReady: readonly string[];
};

/**
 * The app shell: the sidebar and page header on a desktop, the top bar, bottom bar and More sheet
 * on a phone, and the single live stream (`usePanelStream`). A page below it says whether it draws
 * its own `h1` with its route's `handle` (`PanelHandle`).
 */
export function PanelLayout({ onLoggedOut }: { onLoggedOut: () => void }) {
  // A ref, not state: the stream handler reads the current value without the
  // effect having to re-subscribe whenever the pointer moves.
  const pointerOverTable = useRef(false);
  const { pathname } = useLocation();
  const { ready: answersReady, onChatTurn } = useAnswersReady(pathname);
  const { connection, reconnectingSince } = usePanelStream(onLoggedOut, pointerOverTable, onChatTurn);

  // The same queries as the pages read: one cache entry each, no second request. Here (not in a
  // page) so the counts and the tab title work on every page.
  const { badges, alerting } = useNavBadges();
  const health = useLedgerHealth().data;

  // Where the page's own actions go (TopbarActions). State, not a ref: pages read it through
  // context and must re-render once the element exists.
  const [actionsSlot, setActionsSlot] = useState<HTMLElement | null>(null);

  const mobile = useIsMobile();
  // A page may rename itself for a state its route cannot see (usePageTitle).
  const [pageTitle, setPageTitle] = useState<string | null>(null);
  const routeHeading = pageHeading(pathname, useMatches().map((match) => panelHandle(match.handle)));
  const heading = pageTitle === null ? routeHeading : { ...routeHeading, title: pageTitle, phoneTitle: pageTitle };
  // "(2) Sessions · Beacon": the page, so a tab, the history and a screen reader name it, and the
  // number of sessions that need you in front.
  useEffect(() => {
    const page = heading.title === "Beacon" ? "Beacon" : `${heading.title} · Beacon`;
    document.title = alerting > 0 ? `(${alerting}) ${page}` : page;
  }, [alerting, heading.title]);

  const [moreOpen, setMoreOpen] = useState(false);
  // Going to another page closes the sheet (a link in it, or the browser's back button). Resetting
  // state while rendering, guarded by a comparison, is React's way to do it without an effect.
  const [seenPath, setSeenPath] = useState(pathname);
  if (seenPath !== pathname) {
    setSeenPath(pathname);
    setMoreOpen(false);
  }
  // A sheet that was open when the window became a desktop is gone, not waiting for the next phone.
  if (!mobile && moreOpen) setMoreOpen(false);
  const { hidden: barHidden, reveal: revealBar } = useHidingTabBar(pathname, mobile);
  const moreCurrent = MORE_ITEMS.some(({ to }) => to === heading.current);

  const logOut = () => api.logout().finally(onLoggedOut);

  const main = useRef<HTMLElement>(null);
  // A skip link is a jump within the page; the router has nothing to do with it (no fragment in
  // the address, no scroll restoration), so it moves the focus itself.
  const skipToContent = (event: MouseEvent) => {
    event.preventDefault();
    main.current?.focus();
  };
  const skipLink = (
    <a href="#main-content" className="app-skip-link" onClick={skipToContent}>
      Skip to main content
    </a>
  );

  const context: PanelContext = { connection, pointerOverTable, answersReady };
  const content = (
    <main className="content" id="main-content" ref={main} tabIndex={-1}>
      {/* The live region is on the page from the start; the notices are written into it. */}
      <div role="status" className="app-live">
        {connection === "reconnecting" && reconnectingSince !== null && (
          <ReconnectingNotice since={reconnectingSince} />
        )}
        {answersReady.length > 0 && <AnswerReadyNotice ready={answersReady} />}
      </div>
      {health && health.default_partition_rows > 0 && (
        <p role="alert" className="banner">
          {health.default_partition_rows} ledger status entries landed in the default partition: the
          daily <code>ledger.partitions</code> job has not run or failed. Check the worker's log;
          the next run moves them.
        </p>
      )}
      <PageTitleContext value={setPageTitle}>
        {/* A page that is a chunk of its own (routes.tsx) is shown as a page skeleton until it has arrived. */}
        <Suspense fallback={<Skeleton kind="card" count={3} label="Loading the page" announce />}>
          <Outlet context={context} />
        </Suspense>
      </PageTitleContext>
    </main>
  );

  // A phone gets a short top bar and a tab bar at the bottom instead of the sidebar (which would
  // fill the first screen); see styles/shell.css.
  if (mobile) {
    return (
      <TopbarSlotContext value={actionsSlot}>
        <div className="shell shell-mobile">
          {skipLink}
          <PhoneHeader heading={heading} connection={connection} actionsRef={setActionsSlot} />
          {content}
          <PhoneTabBar
            badges={badges}
            current={heading.current}
            hidden={barHidden}
            onReveal={revealBar}
            moreOpen={moreOpen}
            moreCurrent={moreCurrent}
            onMore={() => setMoreOpen(true)}
          />
          <MoreSheet
            open={moreOpen}
            onClose={() => setMoreOpen(false)}
            current={heading.current}
            connection={connection}
            onLogOut={logOut}
          />
        </div>
      </TopbarSlotContext>
    );
  }

  return (
    <TopbarSlotContext value={actionsSlot}>
      <div className="shell">
        {skipLink}
        <AppSidebar badges={badges} current={heading.current} connection={connection} />
        <div className="main-col">
          <PageHeader
            heading={heading}
            connection={connection}
            alerting={alerting}
            onLogOut={logOut}
            actionsRef={setActionsSlot}
          />
          {content}
        </div>
      </div>
    </TopbarSlotContext>
  );
}
