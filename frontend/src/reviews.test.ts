import type { CodeReview, ReviewComment, ReviewFile, ReviewPage, ReviewRun } from "./api/client";
import {
  commentSide,
  commonIndent,
  filterCounts,
  findingsOf,
  firstSentence,
  groupByFile,
  inFilter,
  isBusy,
  kindOf,
  mergeActivity,
  parsePatch,
  runState,
  safeHttpUrl,
  skipReason,
  snippetOf,
  verdictLook,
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
    pr_number: 1,
    commit_sha: "h",
    path: "a.py",
    line: 1,
    side: "RIGHT",
    body: "Body.",
    evidence: null,
    author_kind: "reviewer_model",
    run_id: "run-2",
    state: "draft",
    review_id: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    submitted_at: null,
    outdated: false,
    ...overrides,
  };
}

const RUN = { run_id: "run-2", commit_sha: "h", status: "done" } as ReviewRun;

test("findings are the first sentences of the newest finished run's live model drafts, in file and line order", () => {
  const page = {
    files: [{ path: "b.py" }, { path: "a.py" }],
    runs: [{ ...RUN, run_id: "run-3", status: "running" }, RUN],
    comments: [
      comment({ comment_id: "a9", path: "a.py", line: 9, body: "Nine. Rest." }),
      comment({ comment_id: "b2", path: "b.py", line: 2, body: "Two! Rest." }),
      comment({ comment_id: "a1", path: "a.py", line: 1, body: "One? Rest." }),
      comment({ comment_id: "mine", author_kind: "human", run_id: null }),
      comment({ comment_id: "old", outdated: true }),
      comment({ comment_id: "other-run", run_id: "run-1" }),
    ],
  } as unknown as ReviewPage;
  expect(findingsOf(page).map((f) => [f.number, f.comment.comment_id, f.text])).toEqual([
    [1, "b2", "Two!"],
    [2, "a1", "One?"],
    [3, "a9", "Nine."],
  ]);
});

test("there are no findings before a run has finished", () => {
  const page = { files: FILES, runs: [{ ...RUN, status: "running" }], comments: [comment({})] } as unknown as ReviewPage;
  expect(findingsOf(page)).toEqual([]);
});

test.each([
  ["Plain. Next.", "Plain."],
  ["No full stop at all", "No full stop at all"],
  ["Version 1.2 is out. Then more.", "Version 1.2 is out."],
  ["Line one\nstill one. Two.", "Line one still one."],
  ["", ""],
])("the first sentence of %j is %j", (text, first) => {
  expect(firstSentence(text)).toBe(first);
});

test("a finished run that read an older commit than the head is superseded; a failed one stays failed", () => {
  expect(runState({ ...RUN, commit_sha: "old" }, "h")).toBe("superseded");
  expect(runState(RUN, "h")).toBe("done");
  expect(runState({ ...RUN, status: "failed", commit_sha: "old" }, "h")).toBe("failed");
});

test("the verdict's colour comes from its structured value", () => {
  expect(verdictLook("changes")).toEqual({ tone: "error", word: "would not merge" });
  expect(verdictLook("merge")).toEqual({ tone: "done", word: "would merge" });
  expect(verdictLook("unclear").tone).toBe("waiting");
  expect(verdictLook(null).tone).toBe("idle");
});

test("a comment is one of four kinds, and each filter keeps what it names", () => {
  const all = [
    comment({ comment_id: "m" }),
    comment({ comment_id: "y", author_kind: "human" }),
    comment({ comment_id: "o", outdated: true }),
    comment({ comment_id: "s", state: "submitted" }),
  ];
  expect(all.map(kindOf)).toEqual(["model", "yours", "outdated", "submitted"]);
  expect(filterCounts(all)).toEqual({ all: 4, drafts: 2, model: 1, yours: 1, outdated: 1, submitted: 1, older: 2 });
  expect(all.filter((c) => inFilter(kindOf(c), "older")).map((c) => c.comment_id)).toEqual(["o", "s"]);
});

test("comments are grouped by file in the pull request's order, and a file of the running review comes first", () => {
  const comments = [
    comment({ comment_id: "1", path: "b.py", line: 5 }),
    comment({ comment_id: "2", path: "a.py", line: 9, run_id: null, author_kind: "human" }),
    comment({ comment_id: "3", path: "a.py", line: 2, run_id: null, author_kind: "human" }),
  ];
  const calm = groupByFile(comments, FILES, []);
  expect(calm.map((g) => [g.path, g.comments.map((c) => c.comment_id)])).toEqual([
    ["a.py", ["3", "2"]],
    ["b.py", ["1"]],
  ]);
  const running = groupByFile(comments, FILES, [{ ...RUN, run_id: "run-2", status: "running" }]);
  expect(running.map((g) => [g.path, g.fresh])).toEqual([
    ["b.py", true],
    ["a.py", false],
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

test("a skipped file's reason uses what GitHub says about its diff", () => {
  expect(skipReason("no_diff", { no_patch: "binary" } as ReviewFile)).toBe("binary");
  expect(skipReason("no_diff", { no_patch: "too_large" } as ReviewFile)).toBe("diff too large for GitHub");
  expect(skipReason("no_diff", undefined)).toBe("no diff");
  expect(skipReason("secret", undefined)).toMatch(/secret/);
});

test("the poll is on while a run is open or a review is pending, and its answer is laid over the page", () => {
  expect(isBusy({ runs: [{ ...RUN, status: "queued" }], reviews: [] })).toBe(true);
  expect(isBusy({ runs: [RUN], reviews: [{ state: "pending" } as CodeReview] })).toBe(true);
  expect(isBusy({ runs: [RUN], reviews: [] })).toBe(false);
  const merged = mergeActivity({ files: FILES, comments: [], reviews: [], runs: [] } as unknown as ReviewPage, {
    comments: [comment({})],
    reviews: [],
    runs: [RUN],
  });
  expect(merged.files).toBe(FILES);
  expect(merged.comments).toHaveLength(1);
  expect(merged.runs).toEqual([RUN]);
});
