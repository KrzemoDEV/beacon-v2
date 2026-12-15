import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { kbApi } from "../../api/kb";
import { projectKbKey } from "../../kb";
import { kbRefusal } from "./useKbActions";

/** How often the KB status is read again while a re-read is waited for. */
export const REREAD_POLL_MS = 2000;
/** After this long the panel stops waiting and says so; the read may still happen later. */
export const REREAD_GIVE_UP_MS = 90_000;

export type RereadState =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "done" }
  /** The wait ran out: the read is queued, but the worker has not done it yet. */
  | { kind: "slow" }
  | { kind: "refused"; message: string };

/**
 * "Re-read now" on the KB connection card. The server only queues the read (it pulls the next
 * poll forward), so the answer is not "done": the read is done once the KB status's `last_poll_at`
 * has reached the `requested_at` the server returned. Until then the status is read again every
 * couple of seconds, and after `REREAD_GIVE_UP_MS` the panel stops asking and says it is still
 * waiting (a later `last_poll_at` still turns that into "done"). A refusal is told by its code.
 */
export function useKbRefreshNow(slug: string, lastPollAt: string | null) {
  const queryClient = useQueryClient();
  const [requestedAt, setRequestedAt] = useState<number | null>(null);
  const [gaveUp, setGaveUp] = useState(false);
  const request = useMutation({
    mutationFn: () => kbApi.refresh(slug),
    onMutate: () => {
      setRequestedAt(null);
      setGaveUp(false);
    },
    onSuccess: (queued) => setRequestedAt(Date.parse(queued.requested_at)),
  });

  const read = requestedAt !== null && lastPollAt !== null && Date.parse(lastPollAt) >= requestedAt;
  const waiting = requestedAt !== null && !read && !gaveUp;
  useEffect(() => {
    if (!waiting) return;
    const tick = setInterval(
      () => void queryClient.invalidateQueries({ queryKey: projectKbKey(slug) }),
      REREAD_POLL_MS,
    );
    const stop = setTimeout(() => setGaveUp(true), REREAD_GIVE_UP_MS);
    return () => {
      clearInterval(tick);
      clearTimeout(stop);
    };
  }, [waiting, requestedAt, slug, queryClient]);

  let state: RereadState = { kind: "idle" };
  if (request.isPending) state = { kind: "pending" };
  else if (request.isError) state = { kind: "refused", message: kbRefusal(request.error) };
  else if (read) state = { kind: "done" };
  else if (waiting) state = { kind: "pending" };
  else if (requestedAt !== null) state = { kind: "slow" };
  return { state, start: () => request.mutate() };
}
