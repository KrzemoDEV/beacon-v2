import { useMutation } from "@tanstack/react-query";
import { ApiError, api, type ReviewKind, type ReviewPage } from "../../api/client";
import { useRefreshReview } from "../../reviews";

/** What the page needs to start a review and to say why it cannot. */
export type StartControl = {
  start: (kind: ReviewKind) => void;
  /** The kind being started, or null. */
  pending: ReviewKind | null;
  /** Why no review can be started now (agents off, merged, one open), in the server's words. */
  unavailable: string | null;
  /** What a review would wait for; null when a machine is connected. */
  waitsFor: string | null;
  /** A start that failed for a reason the page does not show by itself. */
  error: string | null;
};

/**
 * Starting a review. The page says up front whether one can start (`start`); a refusal that still
 * arrives (409: another tab was first, the pull request was merged meanwhile) re-reads the page,
 * which then says the same by itself.
 */
export function useStartReview(pullId: string, page: ReviewPage): StartControl {
  const refresh = useRefreshReview(pullId);
  const { available, reason, waits_for } = page.start;
  const send = useMutation({
    mutationFn: (kind: ReviewKind) => api.startReview(pullId, kind),
    onSuccess: refresh,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) return refresh();
    },
  });
  const { error } = send;
  const answered = error instanceof ApiError && error.status === 409 && !available;
  return {
    // The buttons are aria-disabled, not removed, so a click still arrives.
    start: (kind) => {
      if (available && !send.isPending) send.mutate(kind);
    },
    pending: send.isPending ? send.variables : null,
    unavailable: available ? null : (reason ?? "it cannot be started now"),
    waitsFor: waits_for,
    error: error && !answered ? error.message : null,
  };
}
