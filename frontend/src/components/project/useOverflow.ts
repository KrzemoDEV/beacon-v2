import { useLayoutEffect, useState, type RefObject } from "react";

/**
 * True while the element's content is taller than its box: a text clamped to a few lines that has
 * more to show. Measured after layout and again when the element is resized (a phone turned
 * sideways), so the "Show details" button appears only when there is something behind it.
 * `measure` picks the element that is clamped when that is not `ref` itself (the first block of a text).
 */
export function useOverflows(
  ref: RefObject<HTMLElement | null>,
  active: boolean,
  measure: (root: HTMLElement) => HTMLElement | null = (root) => root,
): boolean {
  const [overflows, setOverflows] = useState(false);
  useLayoutEffect(() => {
    const root = ref.current;
    const node = root && measure(root);
    if (!root || !node || !active) return;
    const check = () => setOverflows(node.scrollHeight > node.clientHeight + 1);
    check();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(check);
    observer.observe(root);
    return () => observer.disconnect();
    // `measure` is a pure picker of an element: a new function each render must not re-measure.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref, active]);
  return overflows;
}
