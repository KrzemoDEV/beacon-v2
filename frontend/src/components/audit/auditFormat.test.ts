import type { AuditRow } from "../../api/audit";
import { formatLogTime, formatShortDate, formatStamp, groupByDay, typedTarget } from "./auditFormat";

// Local dates on purpose: "today" is the reader's calendar day, whatever the machine's zone.
const at = (month: number, day: number, hour = 12, minute = 0, second = 0, year = 2026) =>
  new Date(year, month - 1, day, hour, minute, second);
const NOW = at(12, 13, 19, 0);

function row(id: number, when: Date): AuditRow {
  return {
    id,
    at: when.toISOString(),
    actor_kind: "human",
    actor_id: "owner",
    action: "task.create",
    target: null,
    payload_digest: null,
    detail: null,
    outcome: "ok",
  };
}

describe("a row's time", () => {
  test("today and yesterday read as a clock with seconds", () => {
    expect(formatLogTime(at(12, 13, 18, 49, 7).toISOString(), NOW)).toBe("18:49:07");
    expect(formatLogTime(at(12, 12, 8, 5, 9).toISOString(), NOW)).toBe("08:05:09");
  });

  test("earlier days read as a date, with the year only when it is not this one", () => {
    expect(formatLogTime(at(12, 10).toISOString(), NOW)).toBe("10 Dec");
    expect(formatLogTime(at(11, 19).toISOString(), NOW)).toBe("19 Nov");
    expect(formatLogTime(at(11, 19, 12, 0, 0, 2025).toISOString(), NOW)).toBe("19 Nov 2025");
  });

  test("just after midnight is still yesterday for a row from the evening before", () => {
    const now = at(12, 13, 0, 10);
    expect(formatLogTime(at(12, 12, 23, 59, 59).toISOString(), now)).toBe("23:59:59");
  });

  test("a malformed stamp is shown as it came", () => {
    expect(formatLogTime("not a time", NOW)).toBe("not a time");
  });
});

test("the whole stamp names the day, the year and the second", () => {
  expect(formatStamp(at(12, 13, 18, 49, 7).toISOString()).replace(",", "")).toBe("13 Dec 2026 18:49:07");
  expect(formatStamp("not a time")).toBe("not a time");
});

test("the short date of the oldest loaded row", () => {
  expect(formatShortDate(at(11, 19).toISOString(), NOW)).toBe("19 Nov");
});

describe("day groups", () => {
  const rows = [
    row(5, at(12, 13, 18, 0)),
    row(4, at(12, 13, 9, 0)),
    row(3, at(12, 12, 22, 0)),
    row(2, at(12, 10, 12, 0)),
    row(1, at(11, 19, 12, 0)),
  ];

  test("rows fall under Today, Yesterday and Earlier, newest first, with the day named", () => {
    const groups = groupByDay(rows, NOW);
    expect(groups.map((group) => [group.label, group.rows.map((r) => r.id)])).toEqual([
      ["Today · Sun 13 Dec", [5, 4]],
      ["Yesterday · Sat 12 Dec", [3]],
      ["Earlier", [2, 1]],
    ]);
  });

  test("a day with no rows has no heading", () => {
    const groups = groupByDay([row(1, at(11, 19))], NOW);
    expect(groups.map((group) => group.key)).toEqual(["earlier"]);
  });

  test("no rows, no groups", () => {
    expect(groupByDay([], NOW)).toEqual([]);
  });
});

describe("a target is typed from the action's prefix", () => {
  test.each([
    ["task.create", "t-1049", "task:t-1049"],
    ["task.spec_edit", "spec-3", "spec:spec-3"],
    ["session.message", "s-7f3a1c", "session:s-7f3a1c"],
    ["mcp.report_progress", "s-7f3a1c", "session:s-7f3a1c"],
    ["proposal.executed", "prop-9e41", "proposal:prop-9e41"],
    ["project.update", "billing-api", "project:billing-api"],
    ["ledger.partitions_drop", "billing-api", "project:billing-api"],
    ["kb.write", "billing-api/adr-007.md", "kb:billing-api/adr-007.md"],
    ["machine.revoke", "laptop", "machine:laptop"],
    ["machine.enrollment_create", "e-31", "enrollment:e-31"],
    ["agent.connect", "m-1", "machine:m-1"],
    ["agent.dispatch", "act-9", "action:act-9"],
    ["policy.changed", "create_task", "action:create_task"],
    ["review.consult", "9f2c", "pull:9f2c"],
    ["review.merge", "9f2c", "pull:9f2c"],
    ["review.submit", "r-4", "review:r-4"],
    ["auth.login", "192.0.2.10", "client:192.0.2.10"],
  ])("%s on %s reads %s", (action, target, typed) => {
    expect(typedTarget(action, target)).toBe(typed);
  });

  test("nothing to target is nothing", () => {
    expect(typedTarget("auth.login", null)).toBeNull();
    expect(typedTarget("auth.login", "")).toBeNull();
  });

  test("the type comes from the action, never from the target's own text", () => {
    // A session's id is free text from the reporter: one named like another object stays a session.
    expect(typedTarget("session.message", "task:t-1049")).toBe("session:task:t-1049");
    expect(typedTarget("mcp.report_progress", "proposal:p-7")).toBe("session:proposal:p-7");
    expect(typedTarget("task.create", "machine:laptop")).toBe("task:machine:laptop");
  });

  test("only an action known to store a typed target passes it through, and only in its own shape", () => {
    expect(typedTarget("kb.resolve", "adr-request:12")).toBe("adr-request:12");
    // The same action on a page path is a page.
    expect(typedTarget("kb.resolve", "billing-api/adr-007.md")).toBe("kb:billing-api/adr-007.md");
    expect(typedTarget("kb.resolve", "task:t-1")).toBe("kb:task:t-1");
    expect(typedTarget("kb.create", "adr-request:12")).toBe("kb:adr-request:12");
  });

  test("an action whose prefix is not known shows its target as stored", () => {
    expect(typedTarget("ledger.accept", "billing-api:12")).toBe("billing-api:12");
    expect(typedTarget("widget.spin", "task:t-1")).toBe("task:t-1");
    expect(typedTarget("nodot", "x")).toBe("x");
    expect(typedTarget("constructor.toString", "x")).toBe("x");
  });
});
