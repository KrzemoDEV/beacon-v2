import { useEffect, useRef } from "react";

/**
 * Calls `onOutside` when a pointer goes down on something that is not `isInside` (the panel, its
 * child overlays and the button that opened it: a press on that button is its own toggle, not an
 * "outside").
 * `pointerdown` rather than `click`, so a drag that starts inside and ends outside does not
 * dismiss.
 */
export function useOutsideDismiss(
  isInside: (node: Node) => boolean,
  onOutside: () => void,
  active = true,
): void {
  const latest = useRef({ isInside, onOutside });
  useEffect(() => {
    latest.current = { isInside, onOutside };
  });

  useEffect(() => {
    if (!active) return;
    function onPointerDown(event: PointerEvent) {
      const target = event.target;
      if (!(target instanceof Node) || latest.current.isInside(target)) return;
      latest.current.onOutside();
    }
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [active]);
}
