import {
  ago,
  applySessionUpdate,
  countsFor,
  describeMessage,
  machineSessionsPath,
  messageLine,
  needsYou,
  projectRows,
  quietestMachine,
  shownMessage,
  sortSessions,
  span,
  statusSegments,
  taskBars,
  tasksInFlight,
  upsertSession,
} from "./sessions";
import { machine, project, session } from "./test/fakes";

test("newest activity first", () => {
  const old = session({ session_id: "old", last_event_received_at: "2026-11-21T10:00:00Z" });
  const recent = session({ session_id: "new", last_event_received_at: "2026-11-21T11:00:00Z" });
  expect(sortSessions([old, recent]).map((s) => s.session_id)).toEqual(["new", "old"]);
});

test("upsert replaces by id and moves the session to the top", () => {
  const a = session({ session_id: "a", last_event_received_at: "2026-11-21T10:00:00Z" });
  const b = session({ session_id: "b", last_event_received_at: "2026-11-21T11:00:00Z" });
  const aAgain = { ...a, status: "waiting" as const, last_event_received_at: "2026-11-21T12:00:00Z" };

  const result = upsertSession([b, a], aAgain);
  expect(result.map((s) => [s.session_id, s.status])).toEqual([
    ["a", "waiting"],
    ["b", "working"],
  ]);
});

test("upsert adds a new session", () => {
  expect(upsertSession([], session())).toHaveLength(1);
});

test("a session update without a project removes the session from the list", () => {
  const a = session({ session_id: "a" });
  const b = session({ session_id: "b" });

  const result = applySessionUpdate([a, b], { ...a, project_id: null });
  expect(result.map((s) => s.session_id)).toEqual(["b"]);
  // an unlinked session that was never listed does not appear
  expect(applySessionUpdate([b], { ...a, project_id: null })).toEqual([b]);
});

test("an archived session leaves the live lists, and comes back when unarchived", () => {
  const a = session({ session_id: "a" });
  const b = session({ session_id: "b" });
  const archived = { ...a, archived_at: "2026-11-21T13:00:00Z", archived_by: "owner" };
  expect(applySessionUpdate([a, b], archived).map((s) => s.session_id)).toEqual(["b"]);
  expect(applySessionUpdate([b], archived)).toEqual([b]);
  expect(applySessionUpdate([b], a).map((s) => s.session_id).sort()).toEqual(["a", "b"]);
});

test("a session update with a project upserts like before", () => {
  const a = session({ session_id: "a", last_event_received_at: "2026-11-21T10:00:00Z" });
  const aNewer = { ...a, status: "waiting" as const, last_event_received_at: "2026-11-21T12:00:00Z" };

  expect(applySessionUpdate([a], aNewer).map((s) => s.status)).toEqual(["waiting"]);
  expect(applySessionUpdate([], a)).toHaveLength(1);
});

test("ago is short and human", () => {
  const now = Date.parse("2026-11-21T12:00:00Z");
  expect(ago("2026-11-21T11:59:48Z", now)).toBe("12 s");
  expect(ago("2026-11-21T11:56:00Z", now)).toBe("4 min");
  expect(ago("2026-11-21T09:00:00Z", now)).toBe("3 h");
  expect(ago("2026-11-19T12:00:00Z", now)).toBe("2 d");
  expect(ago("2026-11-21T12:00:05Z", now)).toBe("0 s"); // clock skew, never negative
});

test("in place, an update keeps its row and a new session goes on top", () => {
  const a = session({ session_id: "a", last_event_received_at: "2026-11-21T11:00:00Z" });
  const b = session({ session_id: "b", last_event_received_at: "2026-11-21T10:00:00Z" });
  const bNewer = { ...b, status: "waiting" as const, last_event_received_at: "2026-11-21T12:00:00Z" };
  const c = session({ session_id: "c", last_event_received_at: "2026-11-21T12:30:00Z" });

  const updated = upsertSession([a, b], bNewer, { inPlace: true });
  expect(updated.map((s) => [s.session_id, s.status])).toEqual([
    ["a", "working"],
    ["b", "waiting"],
  ]);
  expect(upsertSession(updated, c, { inPlace: true }).map((s) => s.session_id)).toEqual([
    "c",
    "a",
    "b",
  ]);
});

test("span is the same short form as ago, for a number of seconds", () => {
  expect([span(5), span(900), span(10_800), span(172_800)]).toEqual(["5 s", "15 min", "3 h", "2 d"]);
});

test("needs you is the alerting sessions, longest wait first", () => {
  const recent = session({ session_id: "recent", alerting: true, last_event_received_at: "2026-11-21T12:10:00Z" });
  const quiet = session({ session_id: "quiet", alerting: false, status: "waiting" });
  const long = session({ session_id: "long", alerting: true, last_event_received_at: "2026-11-21T12:00:00Z" });

  expect(needsYou([recent, quiet, long]).map((s) => s.session_id)).toEqual(["long", "recent"]);
});

const BY_STATUS = { assigned: 1, blocked: 1, cancelled: 4, done: 3, failed: 1, in_progress: 2, queued: 5, review: 1 };

test("tasks in flight are the ones a session holds or a review waits on, not queued or closed", () => {
  expect(tasksInFlight(BY_STATUS)).toBe(5);
});

test("the task bars merge assigned and in progress into Active, in the tile's order", () => {
  expect(taskBars(BY_STATUS).map((bar) => [bar.label, bar.count, bar.tone])).toEqual([
    ["Queued", 5, "idle"],
    ["Active", 3, "working"],
    ["Blocked", 1, "waiting"],
    ["Review", 1, "review"],
    ["Done", 3, "done"],
    ["Failed", 1, "error"],
  ]);
});

test("session counts become the segments of a bar, one per status", () => {
  const segments = statusSegments({ working: 3, ready: 5, waiting: 2, error: 1, idle: 0, done: 4 });
  expect(segments.map((segment) => [segment.label, segment.count])).toEqual([
    ["working", 3],
    ["your turn", 5],
    ["waiting", 2],
    ["error", 1],
    ["idle", 0],
    ["ended", 4],
  ]);
});

test("counts for a machine filter are that machine's share, zero for a machine with no linked session", () => {
  const zero = { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 };
  const stats = {
    alerting: 3,
    oldest_alert_at: null,
    stale: 1,
    by_status: { ...zero, working: 2, ready: 0, waiting: 3 },
    by_project: [],
    by_machine: [
      { machine: "alpha", stale: 0, alerting: 0, oldest_alert_at: null, by_status: { ...zero, working: 2 } },
      { machine: "beta", stale: 1, alerting: 3, oldest_alert_at: "2026-11-21T12:00:00Z", by_status: { ...zero, waiting: 3 } },
    ],
  };

  expect(countsFor(stats, null)).toBe(stats);
  expect(countsFor(stats, "beta")).toMatchObject({ alerting: 3, stale: 1, by_status: { waiting: 3, working: 0 } });
  expect(countsFor(stats, "ghost")).toEqual({ by_status: zero, stale: 0, alerting: 0, oldest_alert_at: null });
  expect(countsFor(undefined, "beta")).toBeUndefined();
});

test("the board's address for a machine encodes its name", () => {
  expect(machineSessionsPath("studio")).toBe("/sessions?machine=studio");
  expect(machineSessionsPath("a&b=c#d")).toBe("/sessions?machine=a%26b%3Dc%23d");
});

test("the projects tile lists projects with sessions, the busiest first, named when they are known", () => {
  const zero = { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 };
  const stats = {
    alerting: 0,
    oldest_alert_at: null,
    stale: 0,
    by_status: zero,
    by_project: [
      { project_id: "small", stale: 0, by_status: { ...zero, working: 1 } },
      { project_id: "empty", stale: 0, by_status: zero },
      { project_id: "big", stale: 0, by_status: { ...zero, working: 1, done: 3 } },
    ],
    by_machine: [],
  };
  const rows = projectRows(stats, [project({ project_id: "big", name: "billing-api" })]);
  // A project that is not loaded yet shows its id; one with no session is left out.
  expect(rows.map((row) => [row.name, row.total])).toEqual([
    ["billing-api", 4],
    ["small", 1],
  ]);
});

test("a message line reads as its kind and its text, whatever the session reported", () => {
  const prompt = session({ status: "working", last_turn_kind: "prompt", last_turn_message: "Round invoice totals", cwd: null });
  expect(messageLine(prompt)).toMatchObject({ kind: "Prompt", text: "Round invoice totals", mono: false });

  const waiting = session({ status: "waiting", last_message: "Bash: alembic upgrade head", cwd: null });
  expect(messageLine(waiting)).toMatchObject({ kind: "Wants to run", text: "alembic upgrade head", mono: true });

  const notice = session({ status: "waiting", last_message: "Allow Bash: make?", cwd: null });
  expect(messageLine(notice)).toMatchObject({ kind: "Notice", text: "Allow Bash: make?" });

  const cut = session({ status: "idle", last_turn_kind: "finished", last_turn_message: "All done\u2026", cwd: null });
  expect(messageLine(cut).text).toBe("All done\u2026");

  expect(messageLine(session({ status: "working", last_turn_kind: null, last_turn_message: null }))).toMatchObject({
    kind: "",
    text: "No message yet",
  });
});

test("the quietest machine is the one seen longest ago, a never-seen one first", () => {
  const seen = machine({ name: "mac-mini", last_seen_at: "2026-11-21T12:00:00Z" });
  const older = machine({ name: "edge-box", last_seen_at: "2026-11-21T09:00:00Z" });
  const never = machine({ name: "new-box", last_seen_at: null });
  const revoked = machine({ name: "gone", last_seen_at: null, revoked_at: "2026-11-20T00:00:00Z" });

  expect(quietestMachine([seen, older])).toEqual({ name: "edge-box", lastSeenAt: "2026-11-21T09:00:00Z" });
  expect(quietestMachine([seen, never, older, revoked])).toEqual({ name: "new-box", lastSeenAt: null });
  expect(quietestMachine([revoked])).toBeNull();
});

test.each([
  ["a tool the session wants to run", "waiting", "Bash: rm -rf .cache", { tool: "Bash", verb: "wants to run", text: "rm -rf .cache", kicker: null }],
  ["a tool that failed", "error", "Bash: Exit code 1", { tool: "Bash", verb: "failed", text: "Exit code 1", kicker: null }],
  ["a tool in use", "working", "Edit: src/app.tsx", { tool: "Edit", verb: null, text: "src/app.tsx", kicker: null }],
  ["a bare tool name", "working", "Read", { tool: "Read", verb: null, text: "", kicker: null }],
  ["an MCP tool", "working", "mcp__docs__search: caching", { tool: "mcp__docs__search", verb: null, text: "caching", kicker: null }],
  ["a notification", "waiting", "Claude is waiting for your input", { tool: null, verb: null, text: "Claude is waiting for your input", kicker: "Notice" }],
  ["a closed session", "done", null, { tool: null, verb: null, text: "session closed", kicker: "Ended" }],
  ["a failed turn", "error", "rate_limit", { tool: null, verb: null, text: "rate_limit", kicker: "Failed" }],
  ["a prompt that merely starts like a tool", "working", "Note: the cache is cold", { tool: null, verb: null, text: "Note: the cache is cold", kicker: null }],
  ["a prose sentence about a tool", "working", "Read the docs first", { tool: null, verb: null, text: "Read the docs first", kicker: null }],
] as const)("the last message reads as %s", (_name, status, message, expected) => {
  expect(describeMessage(status, message)).toMatchObject(expected);
});

const CURRENT = { source: "current", message: "Bash: rm -rf x" };

test.each([
  ["working", "prompt", "Fix it", { source: "turn", turn: "prompt", message: "Fix it" }],
  ["ready", "finished", "Done.", { source: "turn", turn: "finished", message: "Done." }],
  ["idle", "finished", "Done.", { source: "turn", turn: "finished", message: "Done." }],
  ["done", "finished", "Done.", { source: "turn", turn: "finished", message: "Done." }],
  // A session that needs the human shows why, not an old turn.
  ["waiting", "finished", "Done.", CURRENT],
  ["error", "prompt", "Fix it", CURRENT],
] as const)("a %s session whose last turn is a %s shows %j", (status, kind, message, expected) => {
  const s = session({ status, last_message: "Bash: rm -rf x", last_turn_kind: kind, last_turn_message: message });
  expect(shownMessage(s)).toEqual(expected);
});

test("a session with no turn shows nothing, or its current message when asked to fall back", () => {
  const s = session({ status: "working", last_message: "Bash: ls", last_turn_kind: null, last_turn_message: null });
  expect(shownMessage(s)).toEqual({ source: "none" });
  expect(shownMessage(s, { fallbackToCurrent: true })).toEqual({ source: "current", message: "Bash: ls" });
});

test("a blank turn message counts as no turn", () => {
  const s = session({ status: "idle", last_turn_kind: "finished", last_turn_message: "  " });
  expect(shownMessage(s)).toEqual({ source: "none" });
});
