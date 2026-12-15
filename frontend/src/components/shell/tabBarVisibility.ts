import { useEffect, useState } from "react";

/** Within this many px of the top of the page the bar is always shown. */
export const TOP_ZONE_PX = 80;
/** A page counts as scrolled to its end within this many px (sub-pixel scroll positions). */
const END_TOLERANCE_PX = 2;

/** Where the page is now and where it was at the previous scroll event. */
export type ScrollSample = {
  y: number;
  previousY: number;
  viewportHeight: number;
  pageHeight: number;
};

/**
 * Whether the phone's bottom bar is shown after a scroll event (guide: "Bottom bar"): it slides
 * away while the page scrolls down and returns on the first scroll up, as in Facebook or X, but
 * it is never hidden within 80 px of the top (the first screen) or at the end of the page (nothing
 * left to scroll, and the bar is where the thumb looks for the next page). With no movement it
 * stays as it was.
 */
export function barVisibleAfterScroll(visible: boolean, sample: ScrollSample): boolean {
  const { y, previousY, viewportHeight, pageHeight } = sample;
  if (y <= TOP_ZONE_PX) return true;
  if (y + viewportHeight >= pageHeight - END_TOLERANCE_PX) return true;
  if (y > previousY) return false;
  if (y < previousY) return true;
  return visible;
}

/**
 * Follows the window's scroll and says whether the bar is hidden, plus `reveal` to bring it back.
 * `pathname` shows it again after a navigation: a new page starts with the bar in reach.
 *
 * A hidden bar is `inert`, so focus can never move into it: the Tab key itself reveals it (heard on
 * the document, before the browser moves the focus), and a keyboard user finds it at the end of the
 * page's tab order. `enabled` is false on a desktop, which has no bar: nothing is listened to and
 * nothing re-renders for a scroll.
 */
export function useHidingTabBar(
  pathname: string,
  enabled: boolean,
): { hidden: boolean; reveal: () => void } {
  const [hidden, setHidden] = useState(false);

  // Changing state while rendering, guarded by a comparison, is React's way to reset state when a
  // value changes without an extra render pass through an effect.
  const [seenPath, setSeenPath] = useState(pathname);
  if (seenPath !== pathname) {
    setSeenPath(pathname);
    setHidden(false);
  }

  useEffect(() => {
    if (!enabled) return;
    let previousY = window.scrollY;
    const onScroll = () => {
      const y = window.scrollY;
      const sample = {
        y,
        previousY,
        viewportHeight: window.innerHeight,
        pageHeight: document.documentElement.scrollHeight,
      };
      previousY = y;
      // The updater reads the current value; React skips the render when the answer is the same.
      setHidden((wasHidden) => !barVisibleAfterScroll(!wasHidden, sample));
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Tab") setHidden(false);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [enabled]);

  return { hidden: enabled && hidden, reveal: () => setHidden(false) };
}
