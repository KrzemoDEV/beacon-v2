import { ApiError } from "../../api/client";
import { chatApi, type TurnEvent } from "../../api/chat";
import { retryDelayMs } from "../shell/autoRetry";

/** Whether this is the last event of a turn (docs/ai.md, "How a turn ends"). */
function isLast(event: TurnEvent): boolean {
  if (event.event === "status") return event.data.state === "offline" || event.data.state === "unconfigured";
  return event.event === "done" || event.event === "error";
}

/** Waits, but not past the abort. */
function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      resolve();
    });
  });
}

/**
 * A turn's events from its first to its last, each once. A stream that breaks is opened again after
 * the last event read, waiting longer each time. Returns when the turn is over (its last event, or
 * nothing left to send), when `isOver` says so after a broken stream, or on abort; throws when the
 * server refuses (the turn is gone, the login has expired).
 */
export async function* followTurn(
  conversationId: string,
  turnId: string,
  { signal, isOver }: { signal: AbortSignal; isOver: () => boolean },
): AsyncGenerator<TurnEvent> {
  let lastId: string | null = null;
  let failures = 0;
  while (!signal.aborted) {
    try {
      const events = await chatApi.follow(conversationId, turnId, lastId, signal);
      if (events === null) return;
      for await (const event of events) {
        // Every event carries an object. Anything else is one the connection was cut in the middle
        // of: do not count it as read.
        if (typeof event.data !== "object") break;
        failures = 0;
        lastId = event.id ?? lastId;
        const turnEvent = event as TurnEvent;
        yield turnEvent;
        if (isLast(turnEvent)) return;
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && error.status < 500) throw error;
    }
    if (isOver()) return;
    failures += 1;
    await pause(retryDelayMs(failures), signal);
  }
}
