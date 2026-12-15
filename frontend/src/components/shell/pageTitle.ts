import { createContext, useContext, useEffect } from "react";

/** What `PanelLayout` offers a page: a way to rename the page it shows (`usePageTitle`). */
export const PageTitleContext = createContext<(title: string | null) => void>(() => undefined);

/**
 * Titles the page for a state that lives in its address (a call opened with `?call=`), which the
 * route's `handle` cannot see: the phone's top bar, the tab's `document.title` and the history
 * name it `title` while the page says so. `null` (or leaving the page) returns the route's own
 * title. The page decides when: Audit titles an opened call only on a phone, where the call is a
 * page of its own.
 */
export function usePageTitle(title: string | null) {
  const setTitle = useContext(PageTitleContext);
  useEffect(() => {
    setTitle(title);
    return () => setTitle(null);
  }, [setTitle, title]);
}
