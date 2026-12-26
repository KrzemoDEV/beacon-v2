import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, type PullList, type PullState, type PullSummary, type PullsFilter } from "./api/client";
import type { StatusTone } from "./components/ui/tones";
import { NO_PROJECT } from "./tasks";

// ["pulls", "list", filter] is the list, ["pulls", "page", id] one pull request's review: a `pull`
// frame re-reads the list, and only the page it names (reading a page asks GitHub).
export const pullListKey = ["pulls", "list"] as const;
export const pullPagesKey = ["pulls", "page"] as const;

export const pullPath = (pullId: string) => `/pulls/${encodeURIComponent(pullId)}`;

// Ages and "read … ago" move with nothing happening, so the list is also re-read, like the board.
const REFRESH_MS = 30_000;

export function usePulls(filter: PullsFilter) {
  return useQuery({
    queryKey: [...pullListKey, filter],
    queryFn: () => api.pulls(filter),
    // Another filter keeps the list on screen until its answer comes.
    placeholderData: keepPreviousData,
    refetchInterval: REFRESH_MS,
  });
}

/** The tabs of the list; open pull requests come first. */
export const PULL_STATES: readonly PullState[] = ["open", "merged", "closed"];

/** How many pull requests a state has, of every project (`undefined`), one, or none (`null`). */
export function countPulls(counts: PullList["counts"], state: PullState, projectId: string | null | undefined): number {
  return counts.reduce((sum, c) => sum + (projectId === undefined || c.project_id === projectId ? c[state] : 0), 0);
}

type Named = { project_id: string; slug: string };

/**
 * The project filter's choices: all, each project that has pull requests in `state` (by name), and
 * the repositories no project owns. `value` is what the address holds.
 */
export function projectChoices(counts: PullList["counts"], state: PullState, projects: readonly Named[]) {
  const slugOf = new Map(projects.map((p) => [p.project_id, p.slug]));
  const own = counts
    .flatMap((c) => {
      const slug = c.project_id === null ? undefined : slugOf.get(c.project_id);
      return slug !== undefined && c[state] > 0 ? [{ value: slug, label: slug, count: c[state] }] : [];
    })
    .sort((a, b) => a.label.localeCompare(b.label));
  const loose = countPulls(counts, state, null);
  return [
    { value: "", label: "All projects", count: countPulls(counts, state, undefined) },
    ...own,
    ...(loose > 0 ? [{ value: NO_PROJECT, label: "No project", count: loose }] : []),
  ];
}

/** One line of a pull request's review: who says what, as a lamp and words. */
export type ReviewMark = { tone: StatusTone; label: string };

const OLDER = " · older commit";
const findings = (n: number) => (n === 1 ? "1 finding" : `${n} findings`);

/** Your newest review of it; null before the first. One of an older commit is grey: it no longer counts. */
export function yourMark(review: PullSummary["review"]): ReviewMark | null {
  if (!review) return null;
  const said = {
    APPROVE: { tone: "done", label: "approved" },
    REQUEST_CHANGES: { tone: "error", label: "changes requested" },
    COMMENT: { tone: "idle", label: "commented" },
  } as const;
  const { tone, label } = said[review.event];
  return review.outdated ? { tone: "idle", label: label + OLDER } : { tone, label };
}

/** The model's newest run of it; null before the first. */
export function modelMark(run: PullSummary["run"]): ReviewMark | null {
  if (!run) return null;
  switch (run.status) {
    case "queued":
      return { tone: "idle", label: "model queued" };
    case "running":
      return { tone: "working", label: "model reading" };
    case "failed":
      return { tone: "error", label: "model run failed" };
  }
  const tones = { merge: "done", changes: "error", unclear: "waiting" } as const;
  const words = { merge: "model would merge", changes: "model would not merge", unclear: "model unsure" };
  const said = run.verdict ? words[run.verdict] : "model done";
  const label = `${said} · ${findings(run.comment_count)}`;
  if (run.status === "superseded") return { tone: "idle", label: label + OLDER };
  return { tone: run.verdict ? tones[run.verdict] : "idle", label };
}

/** "owner/name" of a normalised remote ("github.com/owner/name"); null: Beacon does not know which one. */
export const repoName = (repo: string | null) => (repo === null ? "unknown repository" : repo.slice(repo.indexOf("/") + 1));
