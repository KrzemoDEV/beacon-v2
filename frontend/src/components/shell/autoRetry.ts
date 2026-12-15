import { useEffect, useRef } from "react";
import { useNow } from "../../tasks";

/** The first wait before the panel asks the server again, and the longest it ever waits. */
export const RETRY_FIRST_MS = 2_000;
export const RETRY_MAX_MS = 30_000;

/**
 * How long to wait after the `failures`-th failed try in a row: 2 s, 4 s, 8 s, 16 s, then 30 s for
 * as long as the server stays away. Doubling is gentle on a server that is starting up, and the cap
 * means the panel is back within half a minute of the server returning.
 */
export function retryDelayMs(failures: number): number {
  return Math.min(RETRY_FIRST_MS * 2 ** (Math.max(failures, 1) - 1), RETRY_MAX_MS);
}

/**
 * Calls `retry` once the delay for the `failures`-th failure has passed since `failedAt` (a
 * `Date.now()` value), and says how long is left and how long ago the last try was, in whole
 * seconds. A new failure (a new `failedAt`) starts the next wait.
 */
export function useAutoRetry(
  failures: number,
  failedAt: number,
  retry: () => void,
): { secondsLeft: number; secondsSince: number } {
  // The latest callback, read when the timer fires: a parent that passes a new function on every
  // render must not restart the wait.
  const latest = useRef(retry);
  useEffect(() => {
    latest.current = retry;
  });

  const dueAt = failedAt + retryDelayMs(failures);
  useEffect(() => {
    const timer = window.setTimeout(() => latest.current(), Math.max(0, dueAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [dueAt]);

  const now = useNow();
  return {
    secondsLeft: Math.max(0, Math.ceil((dueAt - now) / 1_000)),
    secondsSince: Math.max(0, Math.floor((now - failedAt) / 1_000)),
  };
}
