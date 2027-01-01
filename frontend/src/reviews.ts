import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import {
  api,
  type CommentSide,
  type ReviewActivity,
  type ReviewComment,
  type ReviewFile,
  type ReviewFinding,
  type ReviewPage,
  type ReviewRun,
} from "./api/client";
import type { StatusTone } from "./components/ui";
import { failedReviews, pullPagesKey, theRest } from "./pulls";
import { charsOf } from "./tldr";

export const reviewKey = (pullId: string) => [...pullPagesKey, pullId] as const;
const activityKey = (pullId: string) => [...reviewKey(pullId), "activity"] as const;

const ACTIVE_REFRESH_MS = 3_000;

/** A run has not ended. */
export const isReviewing = (page: Pick<ReviewPage, "runs">) => page.runs.some((r) => r.status === "queued" || r.status === "running");

/** A run that has not ended, or a review GitHub has not confirmed yet. */
export function isBusy(page: Pick<ReviewPage, "runs" | "reviews"> | undefined): boolean {
  return page !== undefined && (isReviewing(page) || page.reviews.some((r) => r.state === "pending"));
}

/** The page with the freshest of what Beacon itself holds, from the activity read. */
export function mergeActivity(page: ReviewPage, activity: ReviewActivity): ReviewPage {
  return { ...page, ...activity };
}

/**
 * The review page. Reading it asks GitHub for the files, so while a run or a submit is under way
 * only Beacon's own database is polled (`/review/activity`) and laid over the page; when that read says the work
 * is over, the page itself is read again.
 */
export function useReview(pullId: string) {
  const queryClient = useQueryClient();
  const page = useQuery({ queryKey: reviewKey(pullId), queryFn: () => api.review(pullId) });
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
    queryKey: activityKey(pullId),
    queryFn: async () => {
      const read = await api.reviewActivity(pullId);
      if (isBusy(read)) {
        reread.current = false;
      } else if (!reread.current) {
        reread.current = true;
        // exact: the page only; the activity key lives under it.
        void queryClient.invalidateQueries({ queryKey: reviewKey(pullId), exact: true });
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
export function useRefreshReview(pullId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: reviewKey(pullId) }),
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

export type FileCount = { findings: number; drafts: number };

/** What waits on each file: open findings of the commit shown, and current drafts. */
export function fileCounts(page: Pick<ReviewPage, "comments" | "findings" | "findings_outdated">): Map<string, FileCount> {
  const counts = new Map<string, FileCount>();
  const at = (path: string) => {
    const count = counts.get(path) ?? { findings: 0, drafts: 0 };
    counts.set(path, count);
    return count;
  };
  for (const finding of liveFindings(page)) at(finding.file).findings += 1;
  for (const draft of currentDrafts(page.comments)) at(draft.path).drafts += 1;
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

/** What a comment is, for the filters and the author lamp: one of three, never two. */
export type CommentKind = "draft" | "outdated" | "submitted";

export function kindOf(comment: ReviewComment): CommentKind {
  if (comment.state === "submitted") return "submitted";
  return comment.outdated ? "outdated" : "draft";
}

/**
 * The comment filters. A desktop has All / Drafts / Outdated / Submitted; a phone's default is
 * Drafts (what the next submit sends) with Older (outdated and submitted) one tap away.
 */
export type CommentFilter = "all" | "drafts" | "outdated" | "submitted" | "older";

export const DESKTOP_FILTERS = ["all", "drafts", "outdated", "submitted"] as const;
export const PHONE_FILTERS = ["drafts", "older"] as const;

export function inFilter(kind: CommentKind, filter: CommentFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "drafts":
      return kind === "draft";
    case "older":
      return kind !== "draft";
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
    outdated: count("outdated"),
    submitted: count("submitted"),
    older: count("older"),
  };
}

export type FileGroup = { path: string; comments: ReviewComment[] };

/** Comments by file, in the order of the pull request's files and by line inside a file. */
export function groupByFile(comments: ReviewComment[], files: ReviewFile[]): FileGroup[] {
  const order = new Map(files.map((f, i) => [f.path, i]));
  const rank = (path: string) => order.get(path) ?? files.length;
  const byPath = new Map<string, ReviewComment[]>();
  for (const comment of comments) byPath.set(comment.path, [...(byPath.get(comment.path) ?? []), comment]);
  return [...byPath.entries()]
    .map(([path, list]) => ({
      path,
      comments: [...list].sort((a, b) => a.line - b.line || a.created_at.localeCompare(b.created_at)),
    }))
    .sort((a, b) => rank(a.path) - rank(b.path) || a.path.localeCompare(b.path));
}

// --- Runs and what they found -----------------------------------------------------------------

export const RUN_TONE: Record<ReviewRun["status"], StatusTone> = {
  queued: "idle",
  running: "working",
  done: "done",
  failed: "error",
  superseded: "idle",
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The runs over the pull request's present changes (its head against its base), in the order they were asked for, without the failed ones a later run of the same reviewer made good. */
export function currentRuns(page: Pick<ReviewPage, "pr" | "runs">): ReviewRun[] {
  // One without a `brief` read file by file, from before runs had findings: history only.
  const { head_sha, base_branch } = page.pr;
  return page.runs.filter((r) => r.commit_sha === head_sha && r.base_branch === base_branch && r.brief !== null && !r.replaced).reverse();
}

/** The model of a run without who serves it: "openrouter/deepseek/deepseek-v4" is "deepseek-v4". */
export const shortModel = (model: string) => model.slice(model.lastIndexOf("/") + 1);

/** How much there is to read about a pull request: what it is for, and the open findings. */
export function reviewChars({ brief, findings }: Pick<ReviewPage, "brief" | "findings">): number {
  const goal = brief?.content;
  return charsOf(
    ...(goal ? [goal.goal, ...goal.criteria, ...goal.questions, ...goal.rules.map((rule) => rule.quote)] : []),
    ...findings.filter((f) => f.state === "open").flatMap((f) => [f.title, f.failure]),
  );
}

/** How many of the findings shown are open, and how many of those are high. */
export function countFindings(findings: readonly ReviewFinding[]) {
  const open = findings.filter((f) => f.state === "open");
  return { open: open.length, high: open.filter((f) => f.severity === "high").length };
}

/** The open findings of the present changes: what stands in the way, and what a request for changes can carry. */
export function liveFindings(page: Pick<ReviewPage, "findings" | "findings_outdated">): ReviewFinding[] {
  return page.findings_outdated ? [] : page.findings.filter((f) => f.state === "open");
}

/** What `run` read, and what the pull request is now: why its findings may not hold any more. */
export function changedSince(page: ReviewPage, run: ReviewRun): string {
  const { head_sha, base_branch } = page.pr;
  return run.commit_sha !== head_sha
    ? `The review read ${shortSha(run.commit_sha)}; the pull request is at ${shortSha(head_sha)} now.`
    : `The review read the changes against ${readableText(run.base_branch ?? "another branch")}; the pull request goes into ${readableText(base_branch)} now.`;
}

/** How the reviews of the present changes stand, as the band's headline and one sentence. */
export type ReviewStanding = { tone: StatusTone; title: string; text: string | null };

export function standing(page: ReviewPage): ReviewStanding {
  const runs = currentRuns(page);
  const open = runs.filter((r) => r.status === "queued" || r.status === "running");
  const done = runs.filter((r) => r.status === "done").length;
  const failed = runs.filter((r) => r.status === "failed").length;
  const found = countFindings(liveFindings(page));
  const missing = failedReviews(failed, runs.length);
  const first = (title: string) => (missing === null ? title : `${missing} · ${title}`);
  const worst = found.high > 0 ? `${found.high} high` : plural(found.open, "finding");
  if (open.length > 0) {
    const waits = open.every((r) => r.status === "queued" && r.brief !== "waiting");
    const soFar = found.open > 0 ? ` · ${worst} so far` : "";
    return {
      tone: waits || missing ? "waiting" : "working",
      title: first((waits ? "Waiting for a machine" : "Reviewing") + soFar),
      text: waits
        ? // Said once for all of them, when it is the same.
          `${sentence(open[0].waits_for ?? "")} It starts by itself, and gives up after a day.`
        : open.length < runs.length
          ? `${runs.length - open.length} of ${runs.length} ended. This page follows the rest.`
          : "It reads the whole repository; a review takes some minutes. This page follows it.",
    };
  }
  if (done > 0) {
    const partly = missing === null ? "" : " There may be more: the failed ones saw nothing.";
    if (found.high > 0) {
      return {
        tone: "error",
        title: first(`${plural(found.high, "high finding")} open`),
        text: `Approving waits until each is fixed, or dismissed with a reason.${partly}`,
      };
    }
    if (found.open > 0) {
      return {
        tone: "waiting",
        title: first(`${plural(found.open, "finding")} open, none high`),
        text: `None of them blocks an approval.${partly}`,
      };
    }
    const dismissed = page.findings.length;
    const cleared = `You dismissed ${dismissed === 1 ? "the one there was" : `all ${dismissed}`}.`;
    if (missing !== null) {
      return {
        tone: "waiting",
        title: first(dismissed > 0 ? "no findings left" : `nothing found by ${theRest(done, runs.length)}`),
        text: `${dismissed > 0 ? `${cleared} ` : ""}This is not a clean review: the failed ones saw nothing.`,
      };
    }
    return {
      tone: "done",
      title: dismissed > 0 ? "No findings left" : "No findings",
      text: dismissed > 0 ? cleared : "The review found nothing wrong.",
    };
  }
  if (failed > 0) {
    return { tone: "error", title: "The review failed", text: sentence(runs[runs.length - 1].error ?? "It stopped without saying why") };
  }
  const outdated = page.runs.find((r) => r.status === "superseded" && r.brief !== null);
  if (outdated) {
    return { tone: "idle", title: "Outdated", text: `${changedSince(page, outdated)} Review it again to see what still holds.` };
  }
  return {
    tone: "idle",
    title: "Not reviewed yet",
    text:
      page.pr.state === "merged"
        ? null
        : "On your machine, read only. Three reviews: one that knows the goal, one that does not, one by a second model.",
  };
}

/** `text` as a sentence of its own: a capital first, a full stop last. */
export function sentence(text: string): string {
  const said = text.trim();
  return said && said[0].toUpperCase() + said.slice(1) + (/[.!?]$/.test(said) ? "" : ".");
}

/** "src/app/cart.py:4"; without a number for a finding about the whole file. */
export const placeOf = (finding: ReviewFinding) => finding.file + (finding.line > 0 ? `:${finding.line}` : "");

/** Where a finding is read: its line in the diff, its file's diff, or the file on GitHub; null: nowhere safe. */
export type FindingPlace = { diff: { path: string; line?: string } } | { href: string } | null;

export function findingPlace(page: ReviewPage, finding: ReviewFinding): FindingPlace {
  const file = page.findings_outdated ? undefined : page.files.find((f) => f.path === finding.file);
  if (file?.patch && inDiff(file, finding)) return { diff: { path: file.path, line: lineKey("RIGHT", finding.line) } };
  if (file?.patch && finding.line === 0) return { diff: { path: file.path } };
  const segments = finding.file.split("/");
  // A browser resolves "..": the link would leave the repository.
  if (segments.some((segment) => segment === "" || segment === "." || segment === "..")) return null;
  const repository = safeHttpUrl(page.pr.url.replace(/\/pull\/\d+$/, ""));
  const commit = page.runs.find((r) => r.run_id === finding.run_id)?.commit_sha;
  if (repository === null || commit === undefined) return null;
  const path = segments.map(encodeURIComponent).join("/");
  return { href: `${repository}/blob/${commit}/${path}${finding.line > 0 ? `#L${finding.line}` : ""}` };
}

/** True when the diff of `file` shows the finding's line. */
export const inDiff = (file: ReviewFile, finding: ReviewFinding) => file.commentable.RIGHT.includes(finding.line);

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
