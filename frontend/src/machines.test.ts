import type { EnrollmentStatus, MachineSummary } from "./api/client";
import {
  actionOutcome,
  agentLine,
  enrollmentPhase,
  groupMachines,
  machineState,
  nameList,
  pageTarget,
  revokeFacts,
  statePill,
  summarizeFleet,
  visibleRange,
} from "./machines";
import { agentAction, machine } from "./test/fakes";

const NOW = Date.parse("2026-11-21T12:00:00Z");

test("a machine that reported within the limit is reporting", () => {
  const m = machine({ last_seen_at: "2026-11-21T11:50:00Z" });
  expect(machineState(m, 900, NOW)).toBe("reporting");
});

test("a machine silent for longer than the limit is stale", () => {
  const m = machine({ last_seen_at: "2026-11-21T11:40:00Z" });
  expect(machineState(m, 900, NOW)).toBe("stale");
});

test("a machine that never reported has no report yet", () => {
  expect(machineState(machine({ last_seen_at: null }), 900, NOW)).toBe("no report yet");
});

test("a revoked machine is revoked, however recently it reported", () => {
  const m = machine({ last_seen_at: "2026-11-21T11:59:00Z", revoked_at: "2026-11-21T11:59:30Z" });
  expect(machineState(m, 900, NOW)).toBe("revoked");
});

const reportedAt = (secondsAgo: number) => new Date(NOW - secondsAgo * 1000).toISOString();

describe("groupMachines", () => {
  test("reporting machines come first, then the ones never heard from, then the silent; revoked are apart", () => {
    const silent = machine({ machine_id: "a", name: "silent", last_seen_at: reportedAt(5000) });
    const fresh = machine({ machine_id: "b", name: "fresh", last_seen_at: reportedAt(60) });
    const waiting = machine({ machine_id: "c", name: "waiting", last_seen_at: null });
    const gone = machine({ machine_id: "d", name: "gone", revoked_at: reportedAt(10) });
    const { enrolled, revoked } = groupMachines([silent, gone, waiting, fresh], 900, NOW);
    expect(enrolled.map((m) => m.name)).toEqual(["fresh", "waiting", "silent"]);
    expect(revoked.map((m) => m.name)).toEqual(["gone"]);
  });

  test("the API's order is kept inside a group", () => {
    const ms = ["x", "y", "z"].map((name) => machine({ machine_id: name, name, last_seen_at: reportedAt(30) }));
    expect(groupMachines(ms, 900, NOW).enrolled.map((m) => m.name)).toEqual(["x", "y", "z"]);
  });
});

describe("statePill", () => {
  test("a stale machine says how long it has been silent", () => {
    const m = machine({ last_seen_at: reportedAt(19 * 3600) });
    expect(statePill(m, "stale", NOW)).toEqual({ tone: "stale", label: "stale · 19 h" });
  });
});

describe("agentLine", () => {
  const agent = (over: Partial<MachineSummary["agent"]>): MachineSummary["agent"] => ({
    enabled: true,
    available: true,
    state: "connected",
    ...over,
  });

  test("a connected agent shows its version, uptime and managed sessions", () => {
    const line = agentLine(
      agent({ agent_version: "0.4.2", connected_at: reportedAt(6 * 3600), managed_sessions: 2 }),
      NOW,
    );
    expect(line).toMatchObject({ tone: "done", label: "Agent connected", switchable: true });
    expect(line.detail).toBe("v0.4.2 · up 6 h · 2 managed sessions");
  });

  test("with the switch off it says Beacon starts nothing instead of counting sessions", () => {
    const line = agentLine(agent({ enabled: false, agent_version: "v0.4.2", managed_sessions: 0 }), NOW);
    expect(line.detail).toContain("Beacon starts no sessions here");
    expect(line.detail).not.toContain("managed");
  });

  test("an offline agent says since when and why the connection closed", () => {
    const line = agentLine(
      agent({ state: "offline", disconnected_at: reportedAt(19 * 3600), close_code: 1001, agent_version: "0.4.0" }),
      NOW,
    );
    expect(line).toMatchObject({ tone: "waiting", label: "Agent offline" });
    expect(line.detail).toBe("since 19 h · closed 1001 (going away) · v0.4.0");
  });

  test("an agent that never connected can still be allowed, or it could never connect", () => {
    expect(agentLine(agent({ state: "not_installed", enabled: false }), NOW)).toMatchObject({
      label: "No agent connected yet",
      switchable: true,
    });
    expect(agentLine(agent({ state: "not_installed" }), NOW)).toMatchObject({
      label: "Waiting for the agent",
      switchable: true,
    });
  });

  test("a refused agent is announced, whether or not it ever connected", () => {
    for (const state of ["not_installed", "offline"] as const) {
      const line = agentLine(agent({ state, enabled: false, refused_at: reportedAt(5 * 60) }), NOW);
      expect(line).toMatchObject({ tone: "waiting", label: "An agent tried to connect, allow it", switchable: true });
      expect(line.detail).toContain("tried 5 min ago");
    }
  });

  test("an old refusal is not mentioned once the agent is allowed, connected or agents are off", () => {
    const refused_at = reportedAt(60);
    expect(agentLine(agent({ state: "not_installed", refused_at }), NOW).label).toBe("Waiting for the agent");
    expect(agentLine(agent({ enabled: false, refused_at }), NOW).label).toBe("Agent connected");
    expect(agentLine(agent({ available: false, enabled: false, refused_at }), NOW).label).toBe("Agents are off");
  });

  test("a Beacon that accepts no agents says so, whatever the machine reports", () => {
    for (const state of ["connected", "offline", "not_installed"] as const) {
      expect(agentLine(agent({ available: false, state }), NOW)).toMatchObject({ label: "Agents are off", switchable: false });
    }
  });
});

describe("summarizeFleet", () => {
  test("counts reporting machines, agents, managed sessions and machines per tool", () => {
    const connected = (name: string, managed: number, tools: string[]) =>
      machine({
        machine_id: name,
        name,
        last_seen_at: reportedAt(60),
        tools,
        agent: { enabled: true, available: true, state: "connected", managed_sessions: managed },
      });
    const fleet = summarizeFleet(
      [
        connected("studio", 2, ["claude-code", "codex"]),
        connected("build-box", 1, ["claude-code"]),
        machine({
          machine_id: "laptop",
          name: "laptop",
          last_seen_at: reportedAt(5000),
          tools: ["claude-code", "omp"],
          agent: { enabled: true, available: true, state: "offline" },
        }),
        machine({ machine_id: "mini", name: "mini", last_seen_at: null }),
      ],
      900,
      NOW,
    );
    expect(fleet).toMatchObject({
      total: 4,
      reporting: 2,
      stale: ["laptop"],
      noReport: ["mini"],
      agentsConnected: 2,
      agentsOffline: ["laptop"],
      agentsNone: ["mini"],
      managed: { total: 3, by: [{ name: "studio", count: 2 }, { name: "build-box", count: 1 }] },
      tools: [
        { tool: "claude-code", machines: 3 },
        { tool: "codex", machines: 1 },
        { tool: "omp", machines: 1 },
      ],
    });
  });
});

test("nameList cuts a long list and counts the rest", () => {
  expect(nameList(["a", "b"])).toBe("a, b");
  expect(nameList(["a", "b", "c", "d"])).toBe("a, b +2");
});

describe("the scroller's visible range", () => {
  // Cards 300 px wide with a 12 px gap: one step is 312 px.
  const step = 312;

  test("at the start it shows 1–3 and can only go on", () => {
    expect(visibleRange(0, step, 5)).toEqual({ from: 1, to: 3, hasPrevious: false, hasNext: true });
  });

  test("a position between two cards snaps to the nearest", () => {
    expect(visibleRange(step * 1.4, step, 5)).toMatchObject({ from: 2, to: 4 });
    expect(visibleRange(step * 1.6, step, 5)).toMatchObject({ from: 3, to: 5 });
  });

  test("it never reports a window past the last card", () => {
    expect(visibleRange(step * 4, step, 5)).toEqual({ from: 3, to: 5, hasPrevious: true, hasNext: false });
  });

  test("three cards or fewer have nothing to scroll", () => {
    expect(visibleRange(0, step, 3)).toEqual({ from: 1, to: 3, hasPrevious: false, hasNext: false });
    expect(visibleRange(0, step, 2)).toEqual({ from: 1, to: 2, hasPrevious: false, hasNext: false });
  });

  test("a row that is not laid out yet shows the first page", () => {
    expect(visibleRange(0, 0, 5)).toMatchObject({ from: 1, to: 3 });
  });

  test("Next moves a page but stops so the last page is full; Previous mirrors it", () => {
    const first = visibleRange(0, step, 5);
    expect(pageTarget(first, "next", 5)).toBe(2);
    expect(pageTarget(visibleRange(step * 2, step, 5), "previous", 5)).toBe(0);
    expect(pageTarget(visibleRange(step, step, 7), "next", 7)).toBe(4);
    expect(pageTarget(visibleRange(step, step, 7), "previous", 7)).toBe(0);
  });
});

describe("enrollmentPhase", () => {
  const expires = "2026-11-21T12:15:00Z";
  const status = (over: Partial<EnrollmentStatus>): EnrollmentStatus => ({
    expires_at: expires,
    used_at: null,
    machine: null,
    ...over,
  });

  test("an unused command waits until it expires", () => {
    expect(enrollmentPhase(status({}), expires, NOW)).toBe("waiting");
    expect(enrollmentPhase(status({}), expires, Date.parse(expires) + 1)).toBe("expired");
    expect(enrollmentPhase(undefined, expires, NOW)).toBe("waiting");
  });

  test("once the command ran the machine exists but has not reported", () => {
    const m = machine({ last_seen_at: null });
    expect(enrollmentPhase(status({ used_at: "2026-11-21T12:01:00Z", machine: m }), expires, NOW)).toBe("registered");
  });

  test("the first report finishes it, even after the command's time is up", () => {
    const m = machine({ last_seen_at: "2026-11-21T12:02:00Z" });
    expect(enrollmentPhase(status({ machine: m }), expires, Date.parse(expires) + 60_000)).toBe("reported");
  });
});

describe("revokeFacts", () => {
  test("names what is cut off: the last report, the agent and the unfinished sessions", () => {
    const m = machine({
      last_seen_at: reportedAt(19 * 3600),
      agent: { enabled: true, available: true, state: "offline", disconnected_at: reportedAt(19 * 3600) },
      sessions: { by_status: { idle: 1, working: 0, ready: 0, waiting: 0, error: 0, done: 4 }, live: 1, stale: 1 },
    });
    expect(revokeFacts(m, NOW)).toEqual({
      lastReport: "19 h ago",
      agent: "offline since 19 h",
      sessions: "1 not finished, 1 stale",
    });
  });

  test("a machine that never reported and has no agent says so", () => {
    expect(revokeFacts(machine({ last_seen_at: null }), NOW)).toEqual({
      lastReport: "never",
      agent: "none installed",
      sessions: "none running",
    });
  });
});

describe("actionOutcome", () => {
  test.each([
    ["queued", "idle", "queued"],
    ["sent", "working", "sent"],
    ["accepted", "working", "running"],
    ["succeeded", "done", "succeeded"],
    ["failed", "error", "failed"],
    ["rejected", "error", "rejected"],
    ["expired", "error", "expired"],
    // A state from a newer backend is shown under its own word, never as a success.
    ["paused", "idle", "paused"],
  ])("%s reads as %s, %s", (state, tone, label) => {
    expect(actionOutcome(agentAction({ state }))).toEqual({ tone, label, error: null, note: null });
  });

  test("an error carries the agent's message and its code, or whichever there is", () => {
    const failed = (error_message: string | null, error_code: string | null) =>
      actionOutcome(agentAction({ state: "failed", error_message, error_code })).error;
    expect(failed("tmux is not installed", "tmux_missing")).toBe("tmux is not installed (tmux_missing)");
    expect(failed(null, "internal")).toBe("internal");
    expect(failed("it broke", null)).toBe("it broke");
  });

  test("a start that worked still says when its session then ended badly", () => {
    const note = (exit: Record<string, unknown>) => actionOutcome(agentAction({ result: { exit } })).note;
    expect(note({ exit_code: 1, is_error: false })).toBe("The session then ended with exit code 1");
    expect(note({ exit_code: 0, is_error: true })).toBe("The session then ended with an error");
    expect(note({ exit_code: 0, is_error: false })).toBeNull();
    expect(note({ exit_code: null, is_error: false })).toBeNull();
  });
});
