import type { CodeReview, ReviewComment, ReviewFile, ReviewFinding, ReviewPage, ReviewRun } from "./api/client";
import {
  commentSide,
  commonIndent,
  fileCounts,
  filterCounts,
  findingPlace,
  groupByFile,
  inFilter,
  isBusy,
  kindOf,
  mergeActivity,
  parsePatch,
  safeHttpUrl,
  snippetOf,
  standing,
} from "./reviews";

const PATCH = ["@@ -10,3 +10,4 @@ def f():", " keep", "-old", "+new", "+extra", "\\ No newline at end of file"].join("\n");

test("numbers lines from the hunk header", () => {
  const lines = parsePatch(PATCH);
  expect(lines.map((l) => [l.kind, l.oldNo, l.newNo])).toEqual([
    ["hunk", null, null],
    ["context", 10, 10],
    ["del", 11, null],
    ["add", null, 11],
    ["add", null, 12],
    ["note", null, null],
  ]);
  expect(lines[2]?.text).toBe("old");
});

test("a second hunk restarts the numbers", () => {
  const lines = parsePatch("@@ -1 +1 @@\n-a\n+b\n@@ -40,2 +40,2 @@\n x\n-y\n+z");
  expect(lines.filter((l) => l.kind === "context")[0]).toMatchObject({ oldNo: 40, newNo: 40 });
});

test("comment side follows the commentable sets", () => {
  const file = {
    commentable: { LEFT: [11], RIGHT: [10, 11] },
  } as ReviewFile;
  const [, context, del, add, extra] = parsePatch(PATCH);
  expect(commentSide(context!, file)).toEqual({ side: "RIGHT", no: 10 });
  expect(commentSide(del!, file)).toEqual({ side: "LEFT", no: 11 });
  expect(commentSide(add!, file)).toEqual({ side: "RIGHT", no: 11 });
  expect(commentSide(extra!, file)).toBeNull();
});

test("only http(s) links are kept", () => {
  expect(safeHttpUrl("https://github.com/o/r/pull/1")).toBe("https://github.com/o/r/pull/1");
  expect(safeHttpUrl("javascript:alert(1)")).toBeNull();
  expect(safeHttpUrl(null)).toBeNull();
});

// --- the derived views of the page -----------------------------------------------------------

const FILES = [
  { path: "a.py", patch: "@@ -1,2 +1,3 @@\n   one\n+  two\n+  three" },
  { path: "b.py", patch: null },
] as ReviewFile[];

function comment(overrides: Partial<ReviewComment>): ReviewComment {
  return {
    comment_id: "c",
    commit_sha: "h",
    path: "a.py",
    line: 1,
    side: "RIGHT",
    body: "Body.",
    author_kind: "human",
    state: "draft",
    review_id: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    submitted_at: null,
    outdated: false,
    ...overrides,
  };
}

const RUN = { run_id: "run-2", commit_sha: "h", base_branch: "main", brief: "with", status: "done", replaced: false, waits_for: null, error: null } as ReviewRun;
const run = (overrides: Partial<ReviewRun>): ReviewRun => ({ ...RUN, ...overrides });
const finding = (overrides: Partial<ReviewFinding> = {}) =>
  ({ finding_id: "f", run_id: "run-2", severity: "high", file: "a.py", line: 2, state: "open", ...overrides }) as ReviewFinding;
const at = (runs: ReviewRun[], findings: ReviewFinding[] = [], findings_outdated = false) =>
  ({
    pr: { head_sha: "h", base_branch: "main", url: "https://github.com/o/r/pull/7" },
    files: [{ ...FILES[0], commentable: { LEFT: [], RIGHT: [1, 2, 3] } }, FILES[1]],
    comments: [],
    runs,
    findings,
    findings_outdated,
  }) as unknown as ReviewPage;

test("the headline is the worst thing that is true of the head's reviews", () => {
  const says = (page: ReviewPage) => [standing(page).tone, standing(page).title];
  const waiting = run({ status: "queued", waits_for: "no connected machine runs reviews" });
  expect(says(at([]))).toEqual(["idle", "Not reviewed yet"]);
  expect(says(at([waiting]))).toEqual(["waiting", "Waiting for a machine"]);
  expect(standing(at([waiting])).text).toContain("No connected machine runs reviews.");
  // Waiting for its brief is Beacon at work, not a machine that is missing.
  expect(says(at([run({ status: "queued", brief: "waiting" })]))).toEqual(["working", "Reviewing"]);
  expect(says(at([run({ status: "running" }), RUN], [finding()]))).toEqual(["working", "Reviewing · 1 high so far"]);
  expect(says(at([RUN], [finding(), finding({ severity: "low" })]))).toEqual(["error", "1 high finding open"]);
  expect(says(at([RUN], [finding({ severity: "medium" })]))).toEqual(["waiting", "1 finding open, none high"]);
  expect(says(at([RUN], [finding({ state: "dismissed" })]))).toEqual(["done", "No findings left"]);
  expect(says(at([RUN]))).toEqual(["done", "No findings"]);
  expect(says(at([run({ status: "failed", error: "omp ended" })]))).toEqual(["error", "The review failed"]);
});

test("a partly failed set of reviews never looks clean: the headline says it first", () => {
  const failed = run({ status: "failed" });
  const says = (runs: ReviewRun[], findings: ReviewFinding[] = []) => {
    const { tone, title } = standing(at(runs, findings));
    return [tone, title];
  };
  expect(says([failed, failed, RUN])).toEqual(["waiting", "2 of 3 reviews failed · nothing found by the third"]);
  expect(says([failed, RUN])).toEqual(["waiting", "1 of 2 reviews failed · nothing found by the other"]);
  // Its reviewer finished a later run: the server says it is replaced.
  expect(says([RUN, run({ status: "failed", replaced: true }), RUN])).toEqual(["done", "No findings"]);
  expect(says([failed, RUN], [finding({ state: "dismissed" })])).toEqual(["waiting", "1 of 2 reviews failed · no findings left"]);
  expect(says([failed, RUN], [finding({ severity: "low" })])).toEqual(["waiting", "1 of 2 reviews failed · 1 finding open, none high"]);
  expect(says([failed, RUN], [finding()])).toEqual(["error", "1 of 2 reviews failed · 1 high finding open"]);
  expect(says([failed, RUN, run({ status: "running" })])).toEqual(["waiting", "1 of 3 reviews failed · Reviewing"]);
});

test("a review of older code is no word about the head", () => {
  const older = run({ status: "superseded", commit_sha: "old" });
  expect(standing(at([older], [finding()], true)).title).toBe("Outdated");
  expect(standing(at([older])).text).toMatch(/^The review read old; the pull request is at /);
  // Against another branch the same commit is another change.
  const elsewhere = run({ status: "superseded", base_branch: "release" });
  expect(standing(at([elsewhere], [finding()], true))).toMatchObject({
    title: "Outdated",
    text: expect.stringMatching(/^The review read the changes against release; /) as string,
  });
  // Nor is one that read file by file, whose findings were not kept.
  expect(standing(at([run({ brief: null })])).title).toBe("Not reviewed yet");
});

test("a finding is read in the diff when the diff shows its line, else on GitHub at the commit it was found on", () => {
  const place = (f: ReviewFinding, outdated = false) => findingPlace(at([RUN], [f], outdated), f);
  expect(place(finding())).toEqual({ diff: { path: "a.py", line: "RIGHT:2" } });
  expect(place(finding({ line: 0 }))).toEqual({ diff: { path: "a.py" } });
  expect(place(finding({ line: 90 }))).toEqual({ href: "https://github.com/o/r/blob/h/a.py#L90" });
  expect(place(finding({ file: "src/a b#.py", line: 0 }))).toEqual({ href: "https://github.com/o/r/blob/h/src/a%20b%23.py" });
  for (const file of ["../../../../evil/repo/blob/main/x.md", "a/./b.py", "a//b.py", "/etc/passwd"]) {
    expect(place(finding({ file }))).toBeNull();
  }
  expect(place(finding(), true)).toEqual({ href: "https://github.com/o/r/blob/h/a.py#L2" });
});

test("a file counts the open findings of the head and the current drafts", () => {
  const page = { ...at([RUN], [finding(), finding({ state: "dismissed" })]), comments: [comment({}), comment({ outdated: true })] };
  expect(fileCounts(page).get("a.py")).toEqual({ findings: 1, drafts: 1 });
  expect(fileCounts({ ...page, findings_outdated: true }).get("a.py")).toEqual({ findings: 0, drafts: 1 });
});

test("a comment is one of three kinds, and each filter keeps what it names", () => {
  const all = [comment({ comment_id: "y" }), comment({ comment_id: "o", outdated: true }), comment({ comment_id: "s", state: "submitted" })];
  expect(all.map(kindOf)).toEqual(["draft", "outdated", "submitted"]);
  expect(filterCounts(all)).toEqual({ all: 3, drafts: 1, outdated: 1, submitted: 1, older: 2 });
  expect(all.filter((c) => inFilter(kindOf(c), "older")).map((c) => c.comment_id)).toEqual(["o", "s"]);
});

test("comments are grouped by file in the pull request's order", () => {
  const comments = [comment({ comment_id: "1", path: "b.py", line: 5 }), comment({ comment_id: "2", line: 9 }), comment({ comment_id: "3", line: 2 })];
  expect(groupByFile(comments, FILES).map((g) => [g.path, g.comments.map((c) => c.comment_id)])).toEqual([
    ["a.py", ["3", "2"]],
    ["b.py", ["1"]],
  ]);
});

test("the code beside a comment is the diff's lines that end at it, never past a hunk header", () => {
  const lines = snippetOf(FILES[0], comment({ line: 3 }));
  expect(lines?.map((l) => [l.newNo, l.text])).toEqual([
    [1, "  one"],
    [2, "  two"],
    [3, "  three"],
  ]);
  expect(snippetOf(FILES[0], comment({ line: 1 }))?.map((l) => l.newNo)).toEqual([1]);
  expect(snippetOf(FILES[0], comment({ line: 40 }))).toBeNull();
  expect(snippetOf(FILES[1], comment({ path: "b.py" }))).toBeNull();
  expect(snippetOf(undefined, comment({}))).toBeNull();
});

test("a removed line's snippet is found by its old number on the LEFT side", () => {
  const file = { path: "a.py", patch: "@@ -4,2 +4,1 @@\n-gone\n keep" } as ReviewFile;
  expect(snippetOf(file, comment({ side: "LEFT", line: 4 }))?.at(-1)?.text).toBe("gone");
});

test("the indent every line shares is what a phone drops", () => {
  expect(commonIndent(["    a", "      b", "    c"])).toBe("    ");
  expect(commonIndent(["\ta", "  b"])).toBe("");
  expect(commonIndent(["", "   x"])).toBe("   ");
  expect(commonIndent([])).toBe("");
});

test("the poll is on while a run is open or a review is pending, and its answer is laid over the page", () => {
  expect(isBusy({ runs: [{ ...RUN, status: "queued" }], reviews: [] })).toBe(true);
  expect(isBusy({ runs: [RUN], reviews: [{ state: "pending" } as CodeReview] })).toBe(true);
  expect(isBusy({ runs: [RUN], reviews: [] })).toBe(false);
  const read = { ...at([RUN], [finding()]), comments: [comment({})], reviews: [], brief: null, start: { available: true, reason: null, waits_for: null } };
  const merged = mergeActivity(at([]), read);
  expect(merged.files).toHaveLength(2);
  expect(merged.comments).toHaveLength(1);
  expect(merged.runs).toEqual([RUN]);
  expect(merged.findings).toHaveLength(1);
});
