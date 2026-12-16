import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { kbApi } from "../../api/kb";
import { kbStatusKey, projectKbKey } from "../../kb";
import { kbRefusal } from "./useKbActions";

/** How often the KB status is read again while a re-read is waited for. */
export const REREAD_POLL_MS = 2000;
/** After this long the panel stops waiting and says so; the read may still happen later. */
export const REREAD_GIVE_UP_MS = 90_000;

export type RereadState =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "done" }
  /** A poll ran after the request but could not read the KB; `message` is the server's error. */
  | { kind: "failed"; message: string }
  /** The wait ran out: the read is queued, but the worker has not done it yet. */
  | { kind: "slow" }
  | { kind: "refused"; message: string };

/**
 * "Re-read now" on the KB connection card. The server only queues the read, so the answer is not
 * "done": the KB status is read every couple of seconds until a poll has run since the request
 * (`last_poll_at >= requested_at`). It is done only when that poll read the KB
 * (`last_ok_at >= requested_at`); a poll that ran but did not is a failure, told with the status's
 * `last_error`. After `REREAD_GIVE_UP_MS` without a poll the panel stops asking and says it is
 * still waiting (a later poll still turns that into "done" or "failed"). A refusal is told by its
 * code.
 */
export function useKbRefreshNow(slug: string) {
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
  // Only asked for once a re-read is waited for: the KB tab does not need the status otherwise.
  const status = useQuery({ queryKey: kbStatusKey, queryFn: kbApi.status, enabled: requestedAt !== null }).data;

  const since = (at: string | null | undefined) =>
    requestedAt !== null && !!at && Date.parse(at) >= requestedAt;
  const read = since(status?.last_ok_at);
  const failed = !read && since(status?.last_poll_at);
  const waiting = requestedAt !== null && !read && !failed && !gaveUp;
  useEffect(() => {
    if (!waiting) return;
    const tick = setInterval(
      () => void queryClient.invalidateQueries({ queryKey: kbStatusKey }),
      REREAD_POLL_MS,
    );
    const stop = setTimeout(() => setGaveUp(true), REREAD_GIVE_UP_MS);
    return () => {
      clearInterval(tick);
      clearTimeout(stop);
    };
  }, [waiting, requestedAt, queryClient]);
  // The card's own "Last poll" comes from the project's KB query: read it once the poll has run.
  const polled = read || failed;
  useEffect(() => {
    if (polled) void queryClient.invalidateQueries({ queryKey: projectKbKey(slug) });
  }, [polled, slug, queryClient]);

  let state: RereadState = { kind: "idle" };
  if (request.isPending) state = { kind: "pending" };
  else if (request.isError) state = { kind: "refused", message: kbRefusal(request.error) };
  else if (read) state = { kind: "done" };
  else if (failed) state = { kind: "failed", message: status?.last_error || "the KB could not be read" };
  else if (waiting) state = { kind: "pending" };
  else if (requestedAt !== null) state = { kind: "slow" };
  return { state, start: () => request.mutate() };
}
