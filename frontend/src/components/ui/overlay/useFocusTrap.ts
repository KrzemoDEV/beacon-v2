import { useEffect, type RefObject } from "react";
import { isTopLayer, lockPage } from "./pageLock";

const TABBABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), ' +
  'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

/** The elements Tab visits inside `container`, in order. (jsdom has no layout: hidden ones are marked, not measured.) */
export function tabbables(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll<HTMLElement>(TABBABLE)].filter(
    (element) => !element.closest("[hidden], [inert]") && element.tabIndex >= 0,
  );
}

/**
 * Where focus goes when an overlay opens: an element that asks for it (`data-autofocus`), else
 * the first item of a menu (its items are focused by arrow keys, so they are not tabbable), else
 * the first control of the body (`data-overlay-body`, so not the Close button of the header),
 * else the container itself.
 */
function initialFocusTarget(container: HTMLElement): HTMLElement {
  const asked = container.querySelector<HTMLElement>("[data-autofocus]");
  if (asked) return asked;
  const item = container.querySelector<HTMLElement>('[role="menu"] [role^="menuitem"]:not([aria-disabled="true"])');
  if (item) return item;
  const body = container.querySelector<HTMLElement>("[data-overlay-body]");
  return (body && tabbables(body)[0]) ?? tabbables(container)[0] ?? container;
}

/** Where focus goes when the opener has gone: the page's main landmark, so a keyboard user is not sent back to the top. */
function fallbackTarget(): HTMLElement | null {
  const main = document.querySelector<HTMLElement>("main, [role='main']");
  if (main && !main.hasAttribute("tabindex")) main.tabIndex = -1;
  return main;
}

/**
 * Focus handling of an overlay, from the moment it is mounted (or `active`) until it goes:
 *  - focus moves into it;
 *  - `modal`: the page behind is locked (no scroll, `inert`: see `lockPage`) and Tab and Shift+Tab
 *    cycle inside it. The Tab handler is on `document`, so it also works when the focus is on
 *    `<body>` (the focused control was removed);
 *  - `restore`: when it goes, focus returns to what had it before (the button that opened it), or
 *    to the page's `<main>` if that button is gone.
 *
 * The container needs `tabIndex={-1}`: it takes the focus when it holds nothing focusable.
 */
export function useFocusTrap(
  container: RefObject<HTMLElement | null>,
  active = true,
  { modal = true, restore = true }: { modal?: boolean; restore?: boolean } = {},
): void {
  useEffect(() => {
    const element = container.current;
    if (!active || !element) return;
    // `<body>` has the focus when nothing does (the opener was removed as the overlay opened).
    const opener =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
    // Focus first: making the opener's page inert would take the focus from it.
    initialFocusTarget(element).focus({ preventScroll: true });
    const release = modal ? lockPage(element) : null;

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Tab" || !element || !isTopLayer(element)) return;
      const items = tabbables(element);
      const first = items[0];
      const last = items[items.length - 1];
      const current = document.activeElement;
      // A popover opened over this modal is a later overlay: it has its own Tab handling.
      if (current && !element.contains(current) && element.compareDocumentPosition(current) & Node.DOCUMENT_POSITION_FOLLOWING) {
        return;
      }
      if (!first || !last) {
        event.preventDefault();
        element.focus();
      } else if (!element.contains(current)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && (current === first || current === element)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && current === last) {
        event.preventDefault();
        first.focus();
      }
    }
    if (modal) document.addEventListener("keydown", onKeyDown);
    return () => {
      if (modal) document.removeEventListener("keydown", onKeyDown);
      release?.();
      if (!restore) return;
      const target = opener?.isConnected ? opener : fallbackTarget();
      target?.focus({ preventScroll: true });
    };
  }, [container, active, modal, restore]);
}
