import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import {
  api,
  type CommentSide,
  type ReviewActivity,
  type ReviewComment,
  type ReviewFile,
  type ReviewPage,
  type ReviewRun,
} from "./api/client";
import type { StatusTone } from "./components/ui";
import { taskKey } from "./tasks";

// The review page sits under the task's key, so a `task` frame from the stream
// (which invalidates ["tasks"]) also re-reads the page.
export const reviewKey = (taskId: string) => [...taskKey(taskId), "review"] as const;
const activityKey = (taskId: string) => [...reviewKey(taskId), "activity"] as const;

const ACTIVE_REFRESH_MS = 3_000;

/** A model run that has not ended, or a review GitHub has not confirmed yet. */
export function isBusy(page: Pick<ReviewPage, "runs" | "reviews"> | undefined): boolean {
  return Boolean(
    page?.runs.some((r) => r.status === "queued" || r.status === "running") ||
      page?.reviews.some((r) => r.state === "pending"),
  );
}

/** The page with the freshest comments, reviews and runs from the activity read. */
export function mergeActivity(page: ReviewPage, activity: ReviewActivity): ReviewPage {
  return { ...page, comments: activity.comments, reviews: activity.reviews, runs: activity.runs };
}

/**
 * The review page. Reading it asks GitHub for the files, so while a model run or a submit is
 * under way (they end in the worker, with nothing on the stream for this page) only Beacon's own
 * database is polled (`/review/activity`) and laid over the page; when that read says the work
 * is over, the page itself is read again.
 */
export function useReview(taskId: string) {
  const queryClient = useQueryClient();
  const page = useQuery({ queryKey: reviewKey(taskId), queryFn: () => api.review(taskId) });
  const busy = isBusy(page.data);
  // The page is asked to be read again once per end of work, not on every poll while that read is
  // slow (a refetch in flight is cancelled by the next invalidation, so GitHub would be asked forever).
  const reread = useRef(false);
  // A new busy period is a new end of work. The page read can be slow enough to see a run as
  // running that has ended before the first poll: that poll must still ask for the page again, so
  // the flag of the period before cannot carry over. (Declared before the activity query: its
  // first read starts in that query's own effect, after this one.)
  useEffect(() => {
    if (busy) reread.current = false;
  }, [busy]);
  const activity = useQuery({
    queryKey: activityKey(taskId),
    queryFn: async () => {
      const read = await api.reviewActivity(taskId);
      if (isBusy(read)) {
        reread.current = false;
      } else if (!reread.current) {
        reread.current = true;
        // exact: the page only; the activity key lives under it.
        void queryClient.invalidateQueries({ queryKey: reviewKey(taskId), exact: true });
      }
      return read;
    },
    enabled: busy,
    refetchInterval: ACTIVE_REFRESH_MS,
  });
  // An activity read from an earlier busy period is older than the page: it would hide a new run.
  const fresh = activity.data !== undefined && activity.dataUpdatedAt >= page.dataUpdatedAt;
  const data = useMemo(
    () => (page.data && busy && fresh && activity.data ? mergeActivity(page.data, activity.data) : page.data),
    [page.data, busy, fresh, activity.data],
  );
  return { data, error: page.error, isPending: page.isPending, refetch: page.refetch };
}

/** After any review write: the page itself (drafts, reviews and runs come with it) and the audit log. */
export function useRefreshReview(taskId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: reviewKey(taskId) }),
      queryClient.invalidateQueries({ queryKey: ["audit"] }),
    ]);
}

export type DiffLine = {
  kind: "hunk" | "add" | "del" | "context" | "note";
  /** The line as GitHub sent it, without its leading +, - or space for code lines. */
  text: string;
  /** Number on the base side (deleted and unchanged lines). */
  oldNo: number | null;
  /** Number on the head side (added and unchanged lines). */
  newNo: number | null;
};

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/**
 * A file's unified-diff `patch` as lines with their old and new numbers,
 * counted from each hunk header. Lines are classified by their first
 * character; nothing is interpreted as markup.
 */
export function parsePatch(patch: string): DiffLine[] {
  const lines: DiffLine[] = [];
  let oldNo = 0;
  let newNo = 0;
  for (const raw of patch.split("\n")) {
    const hunk = HUNK.exec(raw);
    if (hunk) {
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      lines.push({ kind: "hunk", text: raw, oldNo: null, newNo: null });
    } else if (raw.startsWith("+")) {
      lines.push({ kind: "add", text: raw.slice(1), oldNo: null, newNo: newNo++ });
    } else if (raw.startsWith("-")) {
      lines.push({ kind: "del", text: raw.slice(1), oldNo: oldNo++, newNo: null });
    } else if (raw.startsWith(" ")) {
      lines.push({ kind: "context", text: raw.slice(1), oldNo: oldNo++, newNo: newNo++ });
    } else if (raw.startsWith("\\")) {
      // "\ No newline at end of file": belongs to the line above, has no number.
      lines.push({ kind: "note", text: raw, oldNo: null, newNo: null });
    }
    // Anything else (the empty tail after the last newline) is not a diff line.
  }
  return lines;
}

/**
 * The side a comment on this line goes to, or null when GitHub would refuse
 * one. A deleted line is LEFT and an added one RIGHT; an unchanged line is on
 * both, so RIGHT is preferred.
 */
export function commentSide(line: DiffLine, file: ReviewFile): { side: CommentSide; no: number } | null {
  const right = new Set(file.commentable.RIGHT);
  const left = new Set(file.commentable.LEFT);
  if (line.kind === "add" && line.newNo !== null && right.has(line.newNo)) {
    return { side: "RIGHT", no: line.newNo };
  }
  if (line.kind === "del" && line.oldNo !== null && left.has(line.oldNo)) {
    return { side: "LEFT", no: line.oldNo };
  }
  if (line.kind === "context") {
    if (line.newNo !== null && right.has(line.newNo)) return { side: "RIGHT", no: line.newNo };
    if (line.oldNo !== null && left.has(line.oldNo)) return { side: "LEFT", no: line.oldNo };
  }
  return null;
}

/** The key a line is looked up by in `commentsByLine`, e.g. "RIGHT:12". */
export const lineKey = (side: CommentSide, line: number) => `${side}:${line}`;

/**
 * Comments that belong under a line of today's diff, grouped by line: not a
 * discarded draft (gone) and not an outdated one (made on an older commit, its
 * line may hold other code now; the page lists those apart).
 */
export function commentsByLine(comments: ReviewComment[], path: string): Map<string, ReviewComment[]> {
  const grouped = new Map<string, ReviewComment[]>();
  for (const comment of comments) {
    if (comment.path !== path || comment.state === "discarded") continue;
    if (comment.state === "draft" && comment.outdated) continue;
    const key = lineKey(comment.side, comment.line);
    grouped.set(key, [...(grouped.get(key) ?? []), comment]);
  }
  return grouped;
}

/** Drafts that the next submit will send: not discarded, not on an older head commit. */
export function currentDrafts(comments: ReviewComment[]): ReviewComment[] {
  return comments.filter((c) => c.state === "draft" && !c.outdated);
}

export type DraftCount = { model: number; mine: number };

/** How many current drafts each file has, by who wrote them. */
export function draftCounts(comments: ReviewComment[]): Map<string, DraftCount> {
  const counts = new Map<string, DraftCount>();
  for (const draft of currentDrafts(comments)) {
    const count = counts.get(draft.path) ?? { model: 0, mine: 0 };
    if (draft.author_kind === "reviewer_model") count.model += 1;
    else count.mine += 1;
    counts.set(draft.path, count);
  }
  return counts;
}

/** "src/app/main.py" as its folder ("src/app/") and its name ("main.py"). */
export function splitPath(path: string): { dir: string; name: string } {
  const cut = path.lastIndexOf("/") + 1;
  return { dir: path.slice(0, cut), name: path.slice(cut) };
}

/**
 * `url` when it is an http(s) link, else null. PR and review URLs come from
 * GitHub through the server; a `javascript:` value must never reach an href.
 */
export function safeHttpUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

/** The first seven characters of a commit: how the page names one. */
export const shortSha = (sha: string) => sha.slice(0, 7);

// --- Comments: who wrote them, which filter they are in, where they sit ---------------------

/** What a comment is, for the filters and the author lamp: one of four, never two. */
export type CommentKind = "model" | "yours" | "outdated" | "submitted";

export function kindOf(comment: ReviewComment): CommentKind {
  if (comment.state === "submitted") return "submitted";
  if (comment.outdated) return "outdated";
  return comment.author_kind === "reviewer_model" ? "model" : "yours";
}

/**
 * The comment filters. A desktop has All / Model / Yours / Outdated / Submitted; a phone's default
 * is Drafts (what the next submit sends) with Older (outdated and submitted) one tap away.
 */
export type CommentFilter = "all" | "drafts" | "model" | "yours" | "outdated" | "submitted" | "older";

export const DESKTOP_FILTERS = ["all", "model", "yours", "outdated", "submitted"] as const;
export const PHONE_FILTERS = ["drafts", "model", "yours", "older"] as const;

export function inFilter(kind: CommentKind, filter: CommentFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "drafts":
      return kind === "model" || kind === "yours";
    case "older":
      return kind === "outdated" || kind === "submitted";
    default:
      return kind === filter;
  }
}

export function filterCounts(comments: ReviewComment[]): Record<CommentFilter, number> {
  const kinds = comments.map(kindOf);
  const count = (filter: CommentFilter) => kinds.filter((kind) => inFilter(kind, filter)).length;
  return {
    all: kinds.length,
    drafts: count("drafts"),
    model: count("model"),
    yours: count("yours"),
    outdated: count("outdated"),
    submitted: count("submitted"),
    older: count("older"),
  };
}

export type FileGroup = {
  path: string;
  comments: ReviewComment[];
  /** Some of them come from the run that is still going. */
  fresh: boolean;
};

/** The id of the run that is queued or running, if any. */
export function openRun(runs: ReviewRun[]): ReviewRun | undefined {
  return runs.find((r) => r.status === "queued" || r.status === "running");
}

/**
 * Comments by file, in the order of the pull request's files and by line inside a file. A file that
 * holds comments of the running review comes first: new drafts arrive at the top.
 */
export function groupByFile(comments: ReviewComment[], files: ReviewFile[], runs: ReviewRun[]): FileGroup[] {
  const order = new Map(files.map((f, i) => [f.path, i]));
  const rank = (path: string) => order.get(path) ?? files.length;
  const running = openRun(runs)?.run_id;
  const byPath = new Map<string, ReviewComment[]>();
  for (const comment of comments) byPath.set(comment.path, [...(byPath.get(comment.path) ?? []), comment]);
  const groups = [...byPath.entries()].map(([path, list]) => ({
    path,
    comments: [...list].sort((a, b) => a.line - b.line || a.created_at.localeCompare(b.created_at)),
    fresh: running !== undefined && list.some((c) => c.run_id === running),
  }));
  return groups.sort((a, b) => Number(b.fresh) - Number(a.fresh) || rank(a.path) - rank(b.path) || a.path.localeCompare(b.path));
}

// --- The model's run -------------------------------------------------------------------------

/**
 * The newest finished run: done, or done on a commit older than the pull request's head (the server
 * reports that as "superseded"). A failed run is not finished.
 */
export function finishedRun(runs: ReviewRun[]): ReviewRun | undefined {
  return runs.find((r) => r.status === "done" || r.status === "superseded");
}

export const RUN_TONE: Record<ReviewRun["status"], StatusTone> = {
  queued: "idle",
  running: "working",
  done: "done",
  failed: "error",
  superseded: "idle",
};

/** The look of the verdict band: the model's structured verdict, or a plain "done" for an older run without one. */
export function verdictLook(verdict: ReviewRun["verdict"]): { tone: StatusTone; word: string } {
  switch (verdict) {
    case "merge":
      return { tone: "done", word: "would merge" };
    case "changes":
      return { tone: "error", word: "would not merge" };
    case "unclear":
      return { tone: "waiting", word: "no clear verdict" };
    default:
      return { tone: "idle", word: "done" };
  }
}

/** A run's summary as paragraphs: the first is the model's verdict, the rest its reasons. */
export function summaryParts(run: ReviewRun): { lead: string; rest: string[] } {
  const [lead = "", ...rest] = (run.summary ?? "").split(/\n{2,}/).map((part) => part.trim()).filter(Boolean);
  return { lead, rest };
}

/** The files the model read: one step each, then one for the whole pull request. */
export function filesRead(run: ReviewRun): number | null {
  return run.units_total === null ? null : Math.max(0, run.units_total - 1);
}

/** Seconds a finished run took, or null while it runs. */
export function tookSeconds(run: ReviewRun): number | null {
  if (run.finished_at === null) return null;
  return Math.max(0, Math.round((Date.parse(run.finished_at) - Date.parse(run.created_at)) / 1000));
}

/** Why the model did not read a file, in words; `file` says whether GitHub showed a diff at all. */
export function skipReason(reason: "no_diff" | "secret" | "too_large_for_model", file: ReviewFile | undefined): string {
  switch (reason) {
    case "no_diff":
      if (file?.no_patch === "binary") return "binary";
      if (file?.no_patch === "too_large") return "diff too large for GitHub";
      return "no diff";
    case "secret":
      return "looks like it holds a secret";
    case "too_large_for_model":
      return "too large for the model";
  }
}

// --- Findings: the verdict band's numbered list ------------------------------------------------

export type Finding = {
  /** 1-based, in file and line order; the comment's card carries the same number. */
  number: number;
  comment: ReviewComment;
  /** The comment's title as the server gives it (the model's, or the first sentence of an older draft). */
  text: string;
};

/**
 * The newest finished run's model drafts that are still there (not discarded, not outdated), in
 * the order of the pull request's files and by line, named by their titles.
 */
export function findingsOf(page: ReviewPage): Finding[] {
  const run = finishedRun(page.runs);
  if (!run) return [];
  const mine = page.comments.filter(
    (c) => c.run_id === run.run_id && c.author_kind === "reviewer_model" && c.state !== "discarded" && !c.outdated,
  );
  const ordered = groupByFile(mine, page.files, []).flatMap((g) => g.comments);
  // A model draft always has a title from the server; "" only satisfies the type.
  return ordered.map((comment, i) => ({ number: i + 1, comment, text: comment.title ?? "" }));
}

// --- Code shown beside a comment ---------------------------------------------------------------

/** Up to three lines of the diff that end at the commented line, or null when the diff does not hold it. */
export function snippetOf(file: ReviewFile | undefined, comment: ReviewComment): DiffLine[] | null {
  if (!file?.patch) return null;
  const lines = parsePatch(file.patch);
  const at = lines.findIndex((line) =>
    comment.side === "RIGHT"
      ? line.newNo === comment.line && line.kind !== "del"
      : line.oldNo === comment.line && line.kind !== "add",
  );
  if (at < 0) return null;
  const out: DiffLine[] = [];
  for (let i = at; i >= 0 && out.length < 3; i -= 1) {
    const line = lines[i];
    if (line.kind === "hunk" || line.kind === "note") break;
    out.unshift(line);
  }
  return out;
}

/** The leading whitespace every non-blank line shares: a phone drops it so code starts at the edge. */
export function commonIndent(lines: string[]): string {
  const filled = lines.filter((line) => line.trim() !== "");
  if (filled.length === 0) return "";
  let indent = /^[ \t]*/.exec(filled[0])?.[0] ?? "";
  for (const line of filled) {
    while (indent && !line.startsWith(indent)) indent = indent.slice(0, -1);
  }
  return indent;
}

/** "line 12", or "old line 12" for a removed line. */
export function lineOf(comment: Pick<ReviewComment, "side" | "line">): string {
  return `${comment.side === "LEFT" ? "old line" : "line"} ${comment.line}`;
}

// --- Text that comes from the repository -------------------------------------------------------

/** Bidirectional controls: they reorder what is drawn (`invoice<RLO>txt.exe` shows as `invoiceexe.txt`). */
const BIDI = /[\u200E\u200F\u202A-\u202E\u2066-\u2069]/;
/** True when `text` holds a bidirectional control. */
export const hasBidi = (text: string) => BIDI.test(text);

/**
 * A path (or a code line) with every control character and bidi control written out (`\u202e`), so
 * what is drawn is what is there. A file name in a pull request is the working agent's text.
 */
export function readableText(text: string): string {
  let out = "";
  for (const char of text) {
    const code = char.charCodeAt(0);
    const control = code <= 0x1f || (code >= 0x7f && code <= 0x9f) || code === 0x2028 || code === 0x2029;
    out += control || BIDI.test(char) ? `\\u${code.toString(16).padStart(4, "0")}` : char;
  }
  return out;
}
