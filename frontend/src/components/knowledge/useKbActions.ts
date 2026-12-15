import { useMutation } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { type ResolveAction, kbApi } from "../../api/kb";
import { useRefreshKb } from "../../kb";

/**
 * What a refused KB action tells the owner, by the server's code (never by its wording): the codes
 * are in `backend/src/beacon/errors.py`. Anything else is the server's own sentence.
 */
export function kbRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "kb_writes_off") {
      return "KB writes are off: set BEACON_KB_WRITE_URL so Beacon may write. Detach still works.";
    }
    if (error.code === "wrong_write_state") {
      return "This page changed in the meantime, so that choice no longer applies. The list shows where it stands now.";
    }
    if (error.code === "kb_off") return "The KB link is off: set BEACON_KB_URL and restart Beacon.";
    if (error.code === "kb_no_path") return "This project has no KB folder, so there is nothing to read. Link a folder first.";
    if (error.code === "project_archived") return "This project is archived, so its KB is not read.";
    return error.message;
  }
  return error instanceof Error ? error.message : "The request failed.";
}

/**
 * Overwrite / Detach / Resume on a Beacon page, one mutation for the whole card so a refusal
 * stays on the page it belongs to (`variables.id`). When the page is no longer in the state the
 * action needs, the list is read again: the card then shows the truth.
 */
export function useResolveWrite() {
  const refresh = useRefreshKb();
  return useMutation({
    mutationFn: ({ id, action }: { id: number; action: ResolveAction }) => kbApi.resolve(id, action),
    onSuccess: refresh,
    onError: (error) => {
      if (error instanceof ApiError && error.code === "wrong_write_state") void refresh();
    },
  });
}

/** Retry on a failed ADR request. A request that is not failed any more is a 409 without a code: read again. */
export function useRetryAdr() {
  const refresh = useRefreshKb();
  return useMutation({
    mutationFn: (requestId: number) => kbApi.retry(requestId),
    onSuccess: refresh,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void refresh();
    },
  });
}
