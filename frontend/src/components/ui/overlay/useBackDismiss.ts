import { useEffect, useRef } from "react";

// A marker in `history.state` on the entries this module pushes. The router's own bookkeeping
// (`idx`, `key`, `usr`) is copied along, so it sees the same position as before.
const MARK = "__beaconOverlay";

type Layer = { onBack: () => void };
const layers: Layer[] = [];
/** Traversals this module started itself (removing its entry): their `popstate` is not a Back. */
let expected = 0;

function pushEntry(): void {
  window.history.pushState({ ...(window.history.state as object | null), [MARK]: true }, "");
}

let listening = false;

/** The listener stays while a traversal that this module started is still to be heard, or its `popstate` would be taken for a Back. */
function stopListeningIfIdle(): void {
  if (listening && layers.length === 0 && expected === 0) {
    window.removeEventListener("popstate", onPopState);
    listening = false;
  }
}

function onPopState(): void {
  if (expected > 0) {
    expected -= 1;
    stopListeningIfIdle();
    return;
  }
  const top = layers[layers.length - 1];
  if (!top) return;
  // Back took the entry away. Put it back, so the overlay (which may refuse, asking "discard?")
  // still has its entry; it is removed when the overlay goes.
  pushEntry();
  top.onBack();
}

/**
 * Lets the browser's Back button (and a phone's Back gesture) dismiss an overlay instead of
 * leaving the page under it: while `active`, a history entry is pushed, and Back is routed to
 * `onBack` (which closes, or asks first). When the overlay goes by any other way the entry is
 * removed again, so the history is as if it had never been open. With nested overlays only the
 * innermost hears Back.
 *
 * The entry keeps the same URL and the router's own state, so a router sees the same location
 * again, not a navigation.
 */
export function useBackDismiss(onBack: () => void, active = true): void {
  const latest = useRef(onBack);
  useEffect(() => {
    latest.current = onBack;
  });

  useEffect(() => {
    if (!active) return;
    const layer: Layer = { onBack: () => latest.current() };
    if (!listening) {
      window.addEventListener("popstate", onPopState);
      listening = true;
    }
    layers.push(layer);
    pushEntry();
    return () => {
      layers.splice(layers.indexOf(layer), 1);
      // Only take the entry back if it is still the current one: a navigation made while the
      // overlay was open has left it behind, and going back would undo that navigation.
      if ((window.history.state as Record<string, unknown> | null)?.[MARK]) {
        expected += 1;
        window.history.back();
      }
      stopListeningIfIdle();
    };
  }, [active]);
}
