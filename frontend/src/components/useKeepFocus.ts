import { useLayoutEffect, type RefObject } from "react";

/**
 * A button that does its work and goes away with it (Accept on a proposal, Ack on an alert, Assign on
 * a task, Remove on a repository) would drop the focus to the top of the page. When it is taken out
 * while it has the focus, the focus moves to the nearest place that is still there: the card, row or
 * section it was in (`data-focus-home`), or the page's main area.
 */
export function useKeepFocusWhenRemoved(button: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const node = button.current;
    return () => {
      // Still in the page here: the cleanup runs as the button is being taken out.
      if (!node || document.activeElement !== node) return;
      const homes: HTMLElement[] = [];
      for (
        let home = node.closest<HTMLElement>("[data-focus-home]");
        home;
        home = home.parentElement?.closest<HTMLElement>("[data-focus-home]") ?? null
      ) {
        homes.push(home);
      }
      queueMicrotask(() => {
        const target = homes.find((home) => home.isConnected) ?? document.querySelector<HTMLElement>("main");
        target?.focus();
      });
    };
  }, [button]);
}
