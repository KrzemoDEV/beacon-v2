import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, type ReviewEvent, type ReviewFinding, type ReviewPage } from "../../api/client";
import { countFindings, currentDrafts, isReviewing, liveFindings, sentence, useRefreshReview } from "../../reviews";
import { useRefreshTasks } from "../../tasks";

/** The author pushed (`head`, the new commit), or sent the pull request to another branch (`base`), or both. */
export type Moved = { head: string | null; base: string | null };

/** The verdict being written (what goes to GitHub with the drafts and findings) and the way to send it. */
export type VerdictForm = {
  event: ReviewEvent;
  setEvent: (event: ReviewEvent) => void;
  body: string;
  setBody: (body: string) => void;
  /** Whether a request for changes takes this finding along; undefined when the verdict takes none. */
  sends: (finding: ReviewFinding) => boolean | undefined;
  setSends: (finding: ReviewFinding, send: boolean) => void;
  /** Send it. `onSent` runs once GitHub has it and the page is read again. */
  submit: (onSent?: () => void) => void;
  pending: boolean;
  /** Why Submit cannot be pressed now, in a sentence; null when it can. */
  blocked: string | null;
  /** What goes with it: "2 findings and 1 draft go with it · 1 outdated stays behind". */
  summary: string;
  /** The same, shorter, for a phone's bar. */
  shortSummary: string;
  /** A refusal worth showing; the two the page answers by itself (merged, one in flight) are not here. */
  error: string | null;
  /** What the page shows now that the operator did not begin with; null: nothing. Until they say they read it, nothing is sent. */
  moved: Moved | null;
  /** They read it: the verdict is about what the page shows now. */
  acceptMove: () => void;
};

export const VERDICTS: { value: ReviewEvent; label: string; description: string }[] = [
  { value: "COMMENT", label: "Comment", description: "Feedback only; the pull request stays as it is." },
  { value: "REQUEST_CHANGES", label: "Request changes", description: "Blocks the merge until the author pushes again." },
  { value: "APPROVE", label: "Approve", description: "Ready to merge. May go without text." },
];

/** Merging the pull request from Beacon, offered once the newest review approves its head. */
export type MergeForm = {
  available: boolean;
  /** Why the checks do not allow it: Merge is then shown, unavailable, with this. */
  blocked: string | null;
  merge: () => void;
  pending: boolean;
  error: string | null;
};

/**
 * Merge the approved commit the page shows; the pull request's task, if it has one, goes to done. A refusal (409: the page is old, 502:
 * GitHub refused) re-reads the page, which then says why merging is not offered.
 */
export function useMerge(pullId: string, page: ReviewPage): MergeForm {
  const refreshReview = useRefreshReview(pullId);
  const refreshTasks = useRefreshTasks();
  const shown = shownDiff(page);
  const send = useMutation({
    mutationFn: (about: Diff) => api.mergePull(pullId, about),
    onSettled: () => Promise.all([refreshReview(), refreshTasks()]),
  });
  return {
    available: page.merge.available,
    blocked: !page.merge.available && page.ci?.blocking && page.pr.state === "open" ? sentence(page.merge.reason ?? "") : null,
    merge: () => send.mutate(shown),
    pending: send.isPending,
    error: send.error && !saidByMove(send.error, send.variables, shown) ? send.error.message : null,
  };
}

/** What a verdict and a merge are about: this commit against this branch. The server refuses when either is another one by now. */
type Diff = Pick<ReviewPage["pr"], "head_sha" | "base_branch">;
const shownDiff = ({ pr }: ReviewPage): Diff => ({ head_sha: pr.head_sha, base_branch: pr.base_branch });

/** A refusal because the diff moved, once the page shows the new one: `VerdictForm.moved` tells it. */
const saidByMove = (error: Error, sent: Diff | undefined, shown: Diff) =>
  error instanceof ApiError &&
  ((error.code === "head_moved" && shown.head_sha !== sent?.head_sha) ||
    (error.code === "base_moved" && shown.base_branch !== sent?.base_branch));

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/**
 * The verdict form's state, shared by the desktop bar and the phone's sheet. An approval may be
 * empty, but waits while a review has a high finding open; a comment or a request for changes needs a
 * line, a draft or a finding. Until the operator chooses, an open high finding suggests a request for
 * changes; an approval is never suggested. A review GitHub has not confirmed
 * (or one another tab sent) blocks a second one; a pull request that was merged meanwhile (409
 * `pull_request_merged`) re-reads the page, which then shows the merged note instead of the bar.
 *
 * A verdict is about the diff the operator read: a commit against a base branch. The page follows the author (a live
 * frame, or a submit refused with 409 `head_moved` or `base_moved`), so the form remembers the two it began with:
 * when the page shows another one, the text stays and Submit waits until the operator takes what it shows now.
 */
export function useVerdict(pullId: string, page: ReviewPage): VerdictForm {
  const refresh = useRefreshReview(pullId);
  const [chosen, setEvent] = useState<ReviewEvent | null>(null);
  const [ticks, setTicks] = useState<ReadonlyMap<string, boolean>>(new Map());
  const [body, setBody] = useState("");
  const shown = shownDiff(page);
  const [read, setRead] = useState(shown);
  const live = liveFindings(page);
  const { high } = countFindings(live);
  const event = chosen ?? (high > 0 ? "REQUEST_CHANGES" : "COMMENT");
  // Sent once is enough, and a low one is seldom worth the author's time: the operator can tick both.
  const ticked = (f: ReviewFinding) => ticks.get(f.finding_id) ?? (f.severity !== "low" && f.review_id === null);
  const found = event === "REQUEST_CHANGES" ? live.filter(ticked) : [];
  const send = useMutation({
    mutationFn: (about: Diff) =>
      api.submitReview(pullId, { event, ...about, body: body.trim() ? body : null, finding_ids: found.map((f) => f.finding_id) }),
    onSuccess: async () => {
      setBody("");
      setTicks(new Map());
      await refresh();
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) await refresh();
    },
  });

  const drafts = currentDrafts(page.comments);
  const outdated = page.comments.filter((c) => c.state === "draft" && c.outdated).length;
  const inFlight = page.reviews.some((r) => r.state === "pending");
  const empty = event !== "APPROVE" && !body.trim() && drafts.length === 0 && found.length === 0;

  const going = [found.length > 0 && count(found.length, "finding"), drafts.length > 0 && count(drafts.length, "draft")].filter(Boolean);
  const withIt = going.length > 0 ? `${going.join(" and ")} ${found.length + drafts.length === 1 ? "goes" : "go"} with it` : "No drafts go with it";
  const behind = outdated > 0 ? ` · ${outdated} outdated ${outdated === 1 ? "stays" : "stay"} behind` : "";

  const head = shown.head_sha === read.head_sha ? null : shown.head_sha;
  const base = shown.base_branch === read.base_branch ? null : shown.base_branch;
  const moved = head === null && base === null ? null : { head, base };
  const error = send.error;
  const answered =
    error instanceof ApiError &&
    (error.code === "pull_request_merged" || error.code === "submit_in_flight" || saidByMove(error, send.variables, shown));

  return {
    event,
    setEvent,
    body,
    setBody,
    sends: (finding) => (event === "REQUEST_CHANGES" && live.includes(finding) ? ticked(finding) : undefined),
    setSends: (finding, value) => setTicks(new Map(ticks).set(finding.finding_id, value)),
    submit: (onSent) => send.mutate(read, { onSuccess: onSent }),
    pending: send.isPending,
    blocked: inFlight
      ? "A review is being submitted to GitHub…"
      : moved !== null
        ? moved.head !== null
          ? "Read the new commits first."
          : "Read the changes against the new base branch first."
        : empty
          ? "Write a line first, or draft a comment: a verdict needs something to say."
          : event === "APPROVE" && high > 0
            ? `${count(high, "high finding")} open: dismiss ${high === 1 ? "it" : "each"} with a reason, or request changes.`
            : null,
    summary: withIt + behind + (isReviewing(page) ? " · a review is still going" : ""),
    shortSummary: withIt + behind.replace("stays behind", "stays").replace("stay behind", "stay"),
    error: error && !answered ? error.message : null,
    moved,
    acceptMove: () => setRead(shown),
  };
}
