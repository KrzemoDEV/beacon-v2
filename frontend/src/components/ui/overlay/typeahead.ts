import { useRef } from "react";

const RESET_MS = 700;

/**
 * Which item a typed prefix selects, for a menu or a list: the first one from `current`
 * (inclusive) whose label starts with the typed text, wrapping round. Typing the same letter
 * again and again (`typed` is "ss") walks through the items that start with it, as native
 * lists do. -1 when nothing matches.
 */
export function matchTypeahead(labels: readonly string[], typed: string, current: number): number {
  const wanted = typed.toLowerCase();
  const repeated = wanted.length > 1 && [...wanted].every((char) => char === wanted[0]);
  const prefix = repeated ? wanted[0] : wanted;
  // One letter pressed again moves on from the current item; a longer prefix may keep it.
  const start = repeated || wanted.length === 1 ? current + 1 : Math.max(current, 0);
  for (let step = 0; step < labels.length; step += 1) {
    const index = (start + step + labels.length) % labels.length;
    if (labels[index].toLowerCase().startsWith(prefix)) return index;
  }
  return -1;
}

/**
 * Collects typed characters into a prefix that is forgotten after a short pause. `type(key)`
 * returns the prefix so far, or null when `key` is not a printable character (so the caller
 * can leave Tab, Enter and the arrows alone).
 */
export function useTypeahead(): (event: { key: string; ctrlKey: boolean; metaKey: boolean; altKey: boolean }) => string | null {
  const typed = useRef("");
  const timer = useRef<number | undefined>(undefined);
  return (event) => {
    if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return null;
    // A space starts nothing (it activates the item); inside a word ("main br") it is a letter.
    if (event.key === " " && typed.current === "") return null;
    window.clearTimeout(timer.current);
    typed.current += event.key;
    timer.current = window.setTimeout(() => {
      typed.current = "";
    }, RESET_MS);
    return typed.current;
  };
}
