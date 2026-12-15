import { useEffect, useRef } from "react";

// The overlays that listen for Esc, ordered by `rank`: only the highest reacts. Esc closes a
// popover that is open over a modal, and the next Esc closes the modal.
type Entry = { id: symbol; rank: number; handler: () => void };
const entries: Entry[] = [];
// Handed out while rendering. React renders a parent before its children and an overlay opened
// later after one opened earlier, which is the "inside" order; the order of the effects is not
// (children first), so it cannot be used to decide who is innermost.
let ranks = 0;

function onKeyDown(event: KeyboardEvent): void {
  if (event.key !== "Escape" || event.isComposing || event.defaultPrevented) return;
  const top = entries[entries.length - 1];
  if (!top) return;
  event.preventDefault();
  top.handler();
}

/** Calls `onEscape` when Esc is pressed and this is the innermost overlay that listens. */
export function useEscapeKey(onEscape: () => void, active = true): void {
  const rank = useRef(0);
  if (rank.current === 0) rank.current = ++ranks;
  // The latest callback, without re-registering (and so losing the place in the stack)
  // every time a parent re-renders with a new function.
  const latest = useRef(onEscape);
  useEffect(() => {
    latest.current = onEscape;
  });

  useEffect(() => {
    if (!active) return;
    const entry: Entry = { id: Symbol("escape"), rank: rank.current, handler: () => latest.current() };
    if (entries.length === 0) document.addEventListener("keydown", onKeyDown);
    entries.push(entry);
    entries.sort((a, b) => a.rank - b.rank);
    return () => {
      entries.splice(entries.indexOf(entry), 1);
      if (entries.length === 0) document.removeEventListener("keydown", onKeyDown);
    };
  }, [active]);
}
