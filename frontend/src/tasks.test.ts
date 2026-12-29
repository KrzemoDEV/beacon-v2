import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import {
  CLOSED_VISIBLE,
  closedSummary,
  columnOf,
  createdWindow,
  groupByLane,
  laneTotals,
  leaseFraction,
  openTaskCount,
  priorityHint,
  presetOf,
  priorityLevel,
  readRange,
  readSort,
  shortId,
  statusCounts,
  taskRef,
  useNow,
  dependencyChoices,
  waitingOn,
} from "./tasks";
import { lease, task } from "./test/fakes";
import type { TaskStatus } from "./api/client";

const ALL_STATUSES: TaskStatus[] = [
  "queued",
  "assigned",
  "in_progress",
  "blocked",
  "review",
  "done",
  "failed",
  "cancelled",
];

test.each([
  ["queued", "queued"],
  ["assigned", "active"],
  ["in_progress", "active"],
  ["blocked", "active"],
  ["review", "review"],
  ["done", "closed"],
  ["failed", "closed"],
  ["cancelled", "closed"],
] as const)("%s goes to the %s lane", (status, lane) => {
  expect(columnOf(status)).toBe(lane);
});

test("grouping keeps the server's order and loses no task", () => {
  const tasks = ALL_STATUSES.flatMap((status) => [
    task({ task_id: `${status}-1`, status }),
    task({ task_id: `${status}-2`, status }),
  ]);
  const lanes = groupByLane(tasks);
  expect(lanes.queued.map((t) => t.task_id)).toEqual(["queued-1", "queued-2"]);
  expect(Object.values(lanes).flat()).toHaveLength(tasks.length);
  expect(CLOSED_VISIBLE).toBeGreaterThan(0);
});

test("a blocked task comes first in the Active lane only when sorted by priority", () => {
  const input = [
    task({ task_id: "w1", status: "in_progress" }),
    task({ task_id: "b1", status: "blocked" }),
    task({ task_id: "a1", status: "assigned" }),
    task({ task_id: "b2", status: "blocked" }),
  ];
  expect(groupByLane(input).active.map((t) => t.task_id)).toEqual(["w1", "b1", "a1", "b2"]);
  expect(groupByLane(input, "priority").active.map((t) => t.task_id)).toEqual(["b1", "b2", "w1", "a1"]);
});

test("sorting by priority puts the most urgent first and keeps the server's order among equals", () => {
  const lanes = groupByLane(
    [
      task({ task_id: "a", priority: 0 }),
      task({ task_id: "b", priority: 3 }),
      task({ task_id: "c", priority: 0 }),
      task({ task_id: "d", priority: 3 }),
    ],
    "priority",
  );
  expect(lanes.queued.map((t) => t.task_id)).toEqual(["b", "d", "a", "c"]);
});

test("sorting by project goes by slug, tasks of no project last, the server's order within a project", () => {
  const slugs: Record<string, string> = { p1: "zeta", p2: "alpha" };
  const lanes = groupByLane(
    [
      task({ task_id: "a", project_id: "p1" }),
      task({ task_id: "b", project_id: null }),
      task({ task_id: "c", project_id: "p2" }),
      task({ task_id: "d", project_id: "p1" }),
    ],
    "project",
    (id) => slugs[id],
  );
  expect(lanes.queued.map((t) => t.task_id)).toEqual(["c", "a", "d", "b"]);
});

test("the sort and the range are read from the address, bad values ignored", () => {
  expect(readSort(new URLSearchParams("sort=priority"))).toBe("priority");
  expect(readSort(new URLSearchParams("sort=nope"))).toBe("created");
  expect(readSort(new URLSearchParams(""))).toBe("created");
  expect(readRange(new URLSearchParams("from=2026-11-01&to=2026-11-31"))).toEqual({ from: "2026-11-01", to: "" });
  expect(readRange(new URLSearchParams("from=yesterday"))).toEqual({ from: "", to: "" });
});

test("a range is the local midnight of its first day to the midnight after its last", () => {
  const w = createdWindow({ from: "2026-11-01", to: "2026-11-30" });
  expect(w.created_from).toBe(new Date(2026, 10, 1).toISOString());
  expect(w.created_to).toBe(new Date(2026, 11, 1).toISOString());
  expect(createdWindow({ from: "", to: "" })).toEqual({});
  expect(createdWindow({ from: "", to: "2026-11-30" })).toEqual({ created_to: new Date(2026, 11, 1).toISOString() });
});

test("a preset is recognised by its first day, open-ended", () => {
  const now = new Date(2026, 10, 20, 15);
  expect(presetOf({ from: "2026-11-14", to: "" }, now)).toBe("week");
  expect(presetOf({ from: "2026-11-14", to: "2026-11-20" }, now)).toBeNull();
  expect(presetOf({ from: "2026-11-10", to: "" }, now)).toBeNull();
});

test("only a queued task waits", () => {
  const waiting_for = [{ task_id: "dep", title: "The first step", status: "in_progress" as const }];
  expect(waitingOn(task({ waiting_for }))).toEqual(waiting_for);
  expect(waitingOn(task({ waiting_for, status: "review" }))).toEqual([]);
});

describe("dependencyChoices", () => {
  const board = [
    task({ task_id: "self", project_id: "p1" }),
    task({ task_id: "other", title: "Other project", project_id: "p2" }),
    task({ task_id: "later", title: "Waits for self", project_id: "p1" }),
    task({ task_id: "own", title: "Own project", project_id: "p1" }),
    task({ task_id: "closed", title: "Done", project_id: "p1", status: "done" }),
  ];
  const of = { taskId: "self", projectId: "p1", chosen: [], known: [], after: new Set(["later"]) };

  test("offers open tasks, the project's own first, never the task itself or what waits for it", () => {
    expect(dependencyChoices(board, of).map((c) => c.task_id)).toEqual(["own", "other"]);
  });

  test("keeps what is chosen now, even closed or missing from the board", () => {
    const known = [{ task_id: "old", title: "Off the board", status: "done" as const }];
    const choices = dependencyChoices(board, { ...of, chosen: ["closed", "old", "gone"], known });
    expect(choices.map((c) => [c.task_id, c.title])).toEqual([
      ["closed", "Done"],
      ["old", "Off the board"],
      ["gone", "gone"],
      ["own", "Own project"],
      ["other", "Other project"],
    ]);
  });
});

describe("leaseFraction", () => {
  const claimed = "2026-11-21T12:00:00Z";
  const now = Date.parse("2026-11-21T12:10:00Z");

  test("is what is left of the span from the last event to the expiry", () => {
    const l = lease({ claimed_at: claimed, lease_expires_at: "2026-11-21T12:30:00Z" });
    // last event 12:05, expiry 12:30: 25 min span, 20 left at 12:10.
    expect(leaseFraction(l, "2026-11-21T12:05:00Z", now)).toBeCloseTo(0.8);
  });

  test("starts at the claim when the session has not reported since", () => {
    const l = lease({ claimed_at: "2026-11-21T12:06:00Z", lease_expires_at: "2026-11-21T12:21:00Z" });
    expect(leaseFraction(l, "2026-11-21T11:00:00Z", now)).toBeCloseTo(11 / 15);
  });

  test("stays between 0 and 1", () => {
    const l = lease({ claimed_at: claimed, lease_expires_at: "2026-11-21T12:05:00Z" });
    expect(leaseFraction(l, claimed, now)).toBe(0);
    expect(leaseFraction(l, claimed, Date.parse("2026-11-21T11:00:00Z"))).toBe(1);
  });

  test("is unknown without an expiry or without the session", () => {
    expect(leaseFraction(lease({ lease_expires_at: null }), claimed, now)).toBeNull();
    expect(leaseFraction(lease(), undefined, now)).toBeNull();
  });
});

test("a long session id is shortened and a short one is kept", () => {
  expect(shortId("4f1c9d2a0b7a2")).toBe("4f1c…a2");
  expect(shortId("s1")).toBe("s1");
});

test("a long task id is shortened to a handful of characters and a short one is kept", () => {
  expect(taskRef("4f1c9d2a0b7a2e55")).toBe("t-4f1c9d");
  expect(taskRef("t-1042")).toBe("t-1042");
});

test.each([
  [-1000, 0],
  [0, 0],
  [2, 2],
  [3, 3],
  [7, 3],
  [1000, 3],
] as const)("priority %i is shown as P%i", (priority, level) => {
  expect(priorityLevel(priority)).toBe(level);
});

test("a priority says how it sorts against the others", () => {
  expect(priorityHint(1)).toBe("P1 · soon: picked before P0, after P2 and P3");
  expect(priorityHint(0)).toBe("P0 · normal: picked after P1, P2 and P3");
  expect(priorityHint(3)).toBe("P3 · urgent: picked before P0, P1 and P2");
});

describe("the server's counts", () => {
  const by = { queued: 2, assigned: 1, in_progress: 2, blocked: 1, review: 1, done: 7, failed: 1, cancelled: 2 };
  const counts = { by_status: by, by_project: [{ project_id: "p1", by_status: { ...by, queued: 1 } }] };

  test("a lane counts every status it holds, whatever the list loaded", () => {
    expect(laneTotals(by)).toEqual({ queued: 2, active: 4, review: 1, closed: 10 });
  });

  test("one project's counts, none for a project without tasks, all of them without a filter", () => {
    expect(statusCounts(counts, "p1").queued).toBe(1);
    expect(statusCounts(counts, "nobody").queued).toBe(0);
    expect(statusCounts(counts, undefined)).toBe(by);
  });

  test("the older closed work says how it ended, less what the lane already shows", () => {
    const shown = [task({ status: "done" }), task({ status: "failed" }), task({ status: "done" })];
    expect(closedSummary(by, shown)).toBe("5 done · 2 cancelled");
    expect(closedSummary({ done: 0, failed: 0, cancelled: 0 })).toBe("");
  });
});

describe("useNow", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  test("ticks while mounted and stops when unmounted", () => {
    const { result, unmount } = renderHook(() => useNow(1000));
    const first = result.current;
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(result.current - first).toBe(3000);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});

test("open tasks are everything not done, cancelled or failed", () => {
  expect(
    openTaskCount({
      queued: 2,
      assigned: 1,
      in_progress: 3,
      blocked: 1,
      review: 2,
      done: 40,
      failed: 5,
      cancelled: 7,
    }),
  ).toBe(9);
});
