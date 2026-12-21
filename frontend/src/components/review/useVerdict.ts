import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, type ReviewEvent, type ReviewPage } from "../../api/client";
import { currentDrafts, openRun, useRefreshReview } from "../../reviews";
import { useRefreshTasks } from "../../tasks";

/** The verdict being written (what goes to GitHub with the drafts) and the way to send it. */
export type VerdictForm = {
  event: ReviewEvent;
  setEvent: (event: ReviewEvent) => void;
  body: string;
  setBody: (body: string) => void;
  /** Send it. `onSent` runs once GitHub has it and the page is read again. */
  submit: (onSent?: () => void) => void;
  pending: boolean;
  /** Why Submit cannot be pressed now, in a sentence; null when it can. */
  blocked: string | null;
  /** What goes with it: "6 drafts go with it (4 model, 2 yours) · 1 outdated stays behind". */
  summary: string;
  /** The same, shorter, for a phone's bar. */
  shortSummary: string;
  /** A refusal worth showing; the two the page answers by itself (merged, one in flight) are not here. */
  error: string | null;
};

export const VERDICTS: { value: ReviewEvent; label: string; description: string }[] = [
  { value: "COMMENT", label: "Comment", description: "Feedback only; the pull request stays as it is." },
  { value: "REQUEST_CHANGES", label: "Request changes", description: "Blocks the merge until the author pushes again." },
  { value: "APPROVE", label: "Approve", description: "Ready to merge. May go without text." },
];

/** Merging the pull request from Beacon, offered once the newest review approves its head. */
export type MergeForm = {
  available: boolean;
  merge: () => void;
  pending: boolean;
  error: string | null;
};

/**
 * Merge the approved pull request; the task goes to done. A refusal (409: the page is old, 502:
 * GitHub refused) re-reads the page, which then says why merging is not offered.
 */
export function useMerge(taskId: string, page: ReviewPage): MergeForm {
  const refreshReview = useRefreshReview(taskId);
  const refreshTasks = useRefreshTasks();
  const send = useMutation({
    mutationFn: () => api.mergePull(taskId),
    onSettled: () => Promise.all([refreshReview(), refreshTasks()]),
  });
  return {
    available: page.merge.available,
    merge: () => send.mutate(),
    pending: send.isPending,
    error: send.error ? send.error.message : null,
  };
}

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

/**
 * The verdict form's state, shared by the desktop bar and the phone's sheet. An approval may be
 * empty; a comment or a request for changes needs a line or a draft. A review GitHub has not confirmed
 * (or one another tab sent) blocks a second one; a pull request that was merged meanwhile (409
 * `pull_request_merged`) re-reads the page, which then shows the merged note instead of the bar.
 */
export function useVerdict(taskId: string, page: ReviewPage): VerdictForm {
  const refresh = useRefreshReview(taskId);
  const [event, setEvent] = useState<ReviewEvent>("COMMENT");
  const [body, setBody] = useState("");
  const send = useMutation({
    mutationFn: () => api.submitReview(taskId, { event, body: body.trim() ? body : null }),
    onSuccess: async () => {
      setBody("");
      await refresh();
    },
    onError: async (error) => {
      if (error instanceof ApiError && (error.code === "pull_request_merged" || error.code === "submit_in_flight")) {
        await refresh();
      }
    },
  });

  const drafts = currentDrafts(page.comments);
  const byModel = drafts.filter((c) => c.author_kind === "reviewer_model").length;
  const outdated = page.comments.filter((c) => c.state === "draft" && c.outdated).length;
  const inFlight = page.reviews.some((r) => r.state === "pending");
  const empty = event !== "APPROVE" && !body.trim() && drafts.length === 0;
  const running = openRun(page.runs) !== undefined;

  const withIt = `${drafts.length} ${plural(drafts.length, "draft goes", "drafts go")} with it`;
  const behind = outdated > 0 ? ` · ${outdated} outdated ${plural(outdated, "stays", "stay")} behind` : "";
  const summary =
    withIt +
    (drafts.length > 0 ? ` (${byModel} model, ${drafts.length - byModel} yours)` : "") +
    behind +
    (running ? " · the review is still running" : "");

  const error = send.error;
  const answered = error instanceof ApiError && (error.code === "pull_request_merged" || error.code === "submit_in_flight");

  return {
    event,
    setEvent,
    body,
    setBody,
    submit: (onSent) => send.mutate(undefined, { onSuccess: onSent }),
    pending: send.isPending,
    blocked: inFlight
      ? "A review is being submitted to GitHub…"
      : empty
        ? "Write a line or draft a comment first: a verdict needs something to say."
        : null,
    summary,
    shortSummary: withIt + behind.replace("stays behind", "stays").replace("stay behind", "stay"),
    error: error && !answered ? error.message : null,
  };
}
