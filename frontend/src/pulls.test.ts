import { countPulls, projectChoices, reviewersMark, yourMark } from "./pulls";
import type { PullSummary } from "./api/client";

type Reviewed = NonNullable<PullSummary["reviewed"]>;
const reviewed = (overrides: Partial<Reviewed>): Reviewed => ({ state: "done", outdated: false, open: 0, high: 0, ...overrides });

test("the reviewers' mark says how the newest review stands, the worst first", () => {
  expect(reviewersMark(null)).toBeNull();
  expect(reviewersMark(reviewed({ state: "reviewing", open: 2 }))).toEqual({ tone: "working", label: "reviewing" });
  expect(reviewersMark(reviewed({ state: "waiting" }))).toEqual({ tone: "idle", label: "waiting for a machine" });
  expect(reviewersMark(reviewed({ state: "failed" }))).toEqual({ tone: "error", label: "review failed" });
  expect(reviewersMark(reviewed({ open: 3, high: 1 }))).toEqual({ tone: "error", label: "1 high finding" });
  expect(reviewersMark(reviewed({ open: 2 }))).toEqual({ tone: "waiting", label: "2 findings" });
  expect(reviewersMark(reviewed({}))).toEqual({ tone: "done", label: "no findings" });
  // They read older code: whatever they said, it is no green light for this head.
  expect(reviewersMark(reviewed({ outdated: true }))).toEqual({ tone: "idle", label: "no findings · older commit" });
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
