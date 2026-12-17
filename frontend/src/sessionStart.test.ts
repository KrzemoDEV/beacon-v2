import { expect, test } from "vitest";
import type { MachineSummary } from "./api/client";
import { promptRequired, startTargets } from "./sessionStart";
import { machine } from "./test/fakes";

const withAgent = (name: string, agent: Partial<MachineSummary["agent"]>, rest: Partial<MachineSummary> = {}) =>
  machine({
    name,
    agent: { enabled: true, available: true, state: "connected", capabilities: { headless: true, interactive: true }, ...agent },
    ...rest,
  });

test("only machines with a switched-on, connected agent that can start something are offered", () => {
  const targets = startTargets([
    withAgent("ready", {}),
    withAgent("off", { enabled: false }),
    withAgent("gone", { state: "offline" }),
    withAgent("no-agents", { available: false }),
    withAgent("revoked", {}, { revoked_at: "2026-11-22T00:00:00Z" }),
    withAgent("empty", { capabilities: {} }),
    machine({ name: "plain" }),
  ]);
  expect(targets).toEqual([{ name: "ready", tools: ["claude"] }]);
});

test("OMP is offered only where the agent reported the omp capability", () => {
  const targets = startTargets([
    withAgent("both", { capabilities: { headless: true, interactive: true, omp: "19.6.1" } }),
    withAgent("omp-only", { capabilities: { omp: "19.6.1" } }),
    withAgent("claude-only", {}),
  ]);
  expect(targets).toEqual([
    { name: "both", tools: ["claude", "omp"] },
    { name: "omp-only", tools: ["omp"] },
    { name: "claude-only", tools: ["claude"] },
  ]);
});

test("a prompt is required only for Claude Code without a terminal", () => {
  const terminal = withAgent("a", {});
  const headless = withAgent("b", { capabilities: { headless: true } });
  expect(promptRequired(terminal, "claude")).toBe(false);
  expect(promptRequired(headless, "claude")).toBe(true);
  expect(promptRequired(headless, "omp")).toBe(false);
});
