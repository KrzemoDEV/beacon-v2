import { placeOf } from "../../navigation";

/**
 * What a route says about its page to the shell (React Router's `handle`).
 *
 * `ownsHeading`: the page draws its own `h1` (a `DetailHeader`), so the shell's page header shows
 * its title as plain text instead of a second `h1`; `title` then names the kind of page
 * ("Session"). `title` alone names a page that has none of its own ("Page not found").
 * `outsideNav`: the page is not one of the navigation's even when its path starts like one
 * (`/settings/tokens` is not Settings), so no page is lit. `focusTitle`: move focus to the title
 * when the page opens (a page the person did not ask for).
 */
export type PanelHandle = {
  ownsHeading?: boolean;
  title?: string;
  /** The title on a phone, where the bar is narrow ("Not found" for "Page not found"). */
  shortTitle?: string;
  outsideNav?: boolean;
  focusTitle?: boolean;
};

/** `handle` is `unknown` in React Router; this is the one place it is read as a `PanelHandle`. */
export function panelHandle(handle: unknown): PanelHandle {
  return typeof handle === "object" && handle !== null ? (handle as PanelHandle) : {};
}

/** What the shell's page header shows for a path and the handles of the routes that matched it. */
export type PageHeading = {
  kicker: string;
  title: string;
  /** The title in the phone's top bar. */
  phoneTitle: string;
  ownsHeading: boolean;
  focusTitle: boolean;
  /**
   * What identifies "another page" for focus: the section (`/audit` and `/audit/llm` are one page
   * with tabs, so moving between them leaves focus where it is), or the whole path for a page that
   * draws its own heading (every session is its own page).
   */
  focusKey: string;
  /** The path of the navigation entry that is the current page (`/tasks` for a task), if any. */
  current: string | null;
};

export function pageHeading(pathname: string, handles: PanelHandle[]): PageHeading {
  const handle = Object.assign({}, ...handles) as PanelHandle;
  const ownsHeading = handle.ownsHeading ?? false;
  const place = handle.outsideNav ? undefined : placeOf(pathname);
  const title = handle.title ?? place?.label ?? "Beacon";
  return {
    // "Monitor" on a list page; "Monitor · Sessions" on a page below it; "Beacon" off the map.
    kicker: !place ? "Beacon" : ownsHeading ? `${place.group} · ${place.label}` : place.group,
    title,
    phoneTitle: handle.shortTitle ?? title,
    focusKey: ownsHeading ? pathname : (pathname.split("/")[1] ?? ""),
    ownsHeading,
    focusTitle: handle.focusTitle ?? false,
    current: place?.to ?? null,
  };
}
