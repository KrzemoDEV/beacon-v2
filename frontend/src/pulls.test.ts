import { countPulls, projectChoices, reviewersMark, yourMark } from "./pulls";
import type { PullSummary } from "./api/client";

type Reviewed = NonNullable<PullSummary["reviewed"]>;
const reviewed = (overrides: Partial<Reviewed>): Reviewed => ({
  state: "done",
  runs: 1,
  open_runs: 0,
  failed_runs: 0,
  outdated: false,
  open: 0,
  high: 0,
  ...overrides,
});

test("the reviewers' mark says how the newest review stands, the worst first", () => {
  expect(reviewersMark(null)).toBeNull();
  expect(reviewersMark(reviewed({ state: "reviewing", open: 2 }))).toEqual({ tone: "working", label: "reviewing" });
  expect(reviewersMark(reviewed({ state: "waiting" }))).toEqual({ tone: "idle", label: "waiting for a machine" });
  expect(reviewersMark(reviewed({ state: "failed" }))).toEqual({ tone: "error", label: "review failed" });
  expect(reviewersMark(reviewed({ open: 3, high: 1 }))).toEqual({ tone: "error", label: "1 high finding" });
  expect(reviewersMark(reviewed({ open: 2 }))).toEqual({ tone: "waiting", label: "2 findings" });
  expect(reviewersMark(reviewed({}))).toEqual({ tone: "done", label: "no findings" });
  // They read other changes: whatever they said, it is no green light for this head.
  expect(reviewersMark(reviewed({ outdated: true }))).toEqual({ tone: "idle", label: "no findings · outdated" });
});

test("a partly failed set of reviews is never green, and says the failure first", () => {
  const some = (overrides: Partial<Reviewed>) => reviewersMark(reviewed({ runs: 3, failed_runs: 2, ...overrides }));
  expect(some({})).toEqual({ tone: "waiting", label: "2 of 3 reviews failed · nothing found by the third" });
  expect(some({ failed_runs: 1 })).toEqual({ tone: "waiting", label: "1 of 3 reviews failed · nothing found by the others" });
  expect(some({ open: 1 })).toEqual({ tone: "waiting", label: "2 of 3 reviews failed · 1 finding" });
  expect(some({ open: 1, high: 1 })).toEqual({ tone: "error", label: "2 of 3 reviews failed · 1 high finding" });
  expect(some({ state: "reviewing", open_runs: 1 })).toEqual({ tone: "waiting", label: "2 of 3 reviews failed · reviewing" });
  expect(some({ state: "failed", failed_runs: 3 })).toEqual({ tone: "error", label: "review failed" });
});

test("your mark is your newest review, grey once the changes are other ones", () => {
  expect(yourMark(null)).toBeNull();
  expect(yourMark({ event: "APPROVE", outdated: false, submitted_at: null })).toEqual({ tone: "done", label: "approved" });
  expect(yourMark({ event: "APPROVE", outdated: true, submitted_at: null })).toEqual({ tone: "idle", label: "approved · outdated" });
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
