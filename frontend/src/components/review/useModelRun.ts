import { useMutation } from "@tanstack/react-query";
import { ApiError, api, type ReviewPage } from "../../api/client";
import { useEffect, useState } from "react";
import { openRun, useRefreshReview } from "../../reviews";

/** What the page needs to start a model review and to say why it cannot. */
export type ModelRunControl = {
  start: () => void;
  pending: boolean;
  /** Why a run cannot be started now (off, merged, one already going), in the server's words; null when it can. */
  unavailable: string | null;
  /** A start that failed for another reason: shown where the button is. */
  error: string | null;
  /** The model the next run is started with: the one picked, else the reviewer role's. */
  model: string | null;
  /** The models a run may use (the review endpoint's, then OpenRouter's); a picker only when there are two or more. */
  models: string[];
  /** Of those, the ones on OpenRouter: the pull request's code goes to a third party. */
  remote: string[];
  pick: (model: string) => void;
};

/**
 * Starting a model review. The page says up front whether one can start (`model_review`); a refusal
 * that still arrives (409: the model was switched off, the pull request merged meanwhile) is
 * the same kind of answer, and a start that lost a race with another tab (`run_open`) only
 * re-reads the page, which then shows the run that is going.
 */
export function useModelRun(pullId: string, page: ReviewPage): ModelRunControl {
  const refresh = useRefreshReview(pullId);
  const [picked, setPicked] = useState<string | null>(null);
  const { available, reason, models } = page.model_review;
  // A pick the endpoint no longer offers falls back to the reviewer role's model.
  const chosen = picked !== null && models.includes(picked) ? picked : null;
  const start = useMutation({
    mutationFn: () => api.runModelReview(pullId, chosen),
    onSuccess: refresh,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void refresh();
    },
  });
  const { reset } = start;
  // A refusal answers the page as it was: once the page says something else about the model
  // (read again after the refusal, or by a later frame) the page is the truth.
  useEffect(() => reset(), [available, reason, reset]);
  const error = start.error;
  const refused = error instanceof ApiError && error.status === 409 && error.code !== "run_open";
  const running = openRun(page.runs) !== undefined;
  return {
    start: () => start.mutate(),
    pending: start.isPending,
    unavailable: running ? null : refused ? error.message : available ? null : reason,
    error: error && !refused && !(error instanceof ApiError && error.code === "run_open") ? error.message : null,
    model: chosen ?? page.model_review.model,
    models,
    remote: page.model_review.remote_models,
    pick: setPicked,
  };
}
