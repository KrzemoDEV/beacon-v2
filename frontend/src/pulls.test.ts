import { countPulls, modelMark, projectChoices, yourMark } from "./pulls";
import type { PullSummary } from "./api/client";

type Run = NonNullable<PullSummary["run"]>;
const run = (overrides: Partial<Run>): Run => ({ status: "done", verdict: null, comment_count: 0, ...overrides });

test("the model's mark says how its newest run stands, its verdict and its findings", () => {
  expect(modelMark(null)).toBeNull();
  expect(modelMark(run({ status: "running", comment_count: 2 }))).toEqual({ tone: "working", label: "model reading" });
  expect(modelMark(run({ status: "failed" }))).toEqual({ tone: "error", label: "model run failed" });
  expect(modelMark(run({ verdict: "changes", comment_count: 3 }))).toEqual({ tone: "error", label: "model would not merge · 3 findings" });
  expect(modelMark(run({ verdict: "merge", comment_count: 1 }))).toEqual({ tone: "done", label: "model would merge · 1 finding" });
  // It read older code: whatever it said, it is no green light for this head.
  expect(modelMark(run({ status: "superseded", verdict: "merge" }))).toEqual({
    tone: "idle",
    label: "model would merge · 0 findings · older commit",
  });
});

test("your mark is your newest review, grey once it is of an older commit", () => {
  expect(yourMark(null)).toBeNull();
  expect(yourMark({ event: "APPROVE", outdated: false, submitted_at: null })).toEqual({ tone: "done", label: "approved" });
  expect(yourMark({ event: "APPROVE", outdated: true, submitted_at: null })).toEqual({ tone: "idle", label: "approved · older commit" });
  expect(yourMark({ event: "REQUEST_CHANGES", outdated: false, submitted_at: null })?.label).toBe("changes requested");
});

test("the project filter offers the projects that have pull requests in the state, and none", () => {
  const counts = [
    { project_id: "p2", open: 1, merged: 0, closed: 0 },
    { project_id: "p1", open: 2, merged: 5, closed: 0 },
    { project_id: null, open: 3, merged: 0, closed: 1 },
  ];
  const projects = [
    { project_id: "p1", slug: "billing" },
    { project_id: "p2", slug: "api" },
  ];
  expect(projectChoices(counts, "open", projects).map((c) => [c.label, c.count])).toEqual([
    ["All projects", 6],
    ["api", 1],
    ["billing", 2],
    ["No project", 3],
  ]);
  expect(projectChoices(counts, "merged", projects).map((c) => c.label)).toEqual(["All projects", "billing"]);
  expect(countPulls(counts, "closed", null)).toBe(1);
  expect(countPulls(counts, "merged", "p2")).toBe(0);
});
