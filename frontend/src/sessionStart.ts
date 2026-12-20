import type { MachineSummary, StartSession } from "./api/client";

export type StartTool = StartSession["tool"];

/** A machine where Beacon can start a session now, and what it can start there. */
export type StartTarget = { name: string; tools: StartTool[] };

/** The words for each tool in the panel. */
export const TOOL_LABEL: Record<StartTool, string> = {
  claude: "Claude Code",
  omp: "OMP",
};

/**
 * The machines a session can be started on, from what each agent reported: its agent is allowed
 * and connected, and it can start at least one tool. OMP needs the agent's `omp` capability (omp
 * found, tmux there); Claude Code needs its `headless` or `interactive` capability.
 */
export function startTargets(machines: MachineSummary[]): StartTarget[] {
  const targets: StartTarget[] = [];
  for (const machine of machines) {
    const { agent } = machine;
    if (
      machine.revoked_at ||
      !agent.available ||
      !agent.enabled ||
      agent.state !== "connected"
    )
      continue;
    const caps = agent.capabilities ?? {};
    const tools: StartTool[] = [];
    if (caps.headless || caps.interactive) tools.push("claude");
    if (caps.omp) tools.push("omp");
    if (tools.length > 0) targets.push({ name: machine.name, tools });
  }
  return targets;
}

/**
 * The machines a session can be started on for a task: start targets whose agent takes a session id
 * from Beacon (`preset_session_id`, so the session can be handed the task when it first reports), and
 * where Beacon knows a folder of the task's project (`folderMachines`, which also honours the task's
 * machine pin).
 */
export function taskStartTargets(
  machines: MachineSummary[],
  folderMachines: string[],
): StartTarget[] {
  const able = new Set(
    machines
      .filter((m) => m.agent.capabilities?.preset_session_id)
      .map((m) => m.name),
  );
  const known = new Set(folderMachines);
  return startTargets(machines).filter(
    (t) => able.has(t.name) && known.has(t.name),
  );
}

/**
 * Whether the session needs a prompt: Claude Code runs headless where the agent has no terminal
 * (tmux), and a headless run has nothing to do without one. OMP always opens in a terminal.
 */
export function promptRequired(
  machine: MachineSummary | undefined,
  tool: StartTool,
): boolean {
  if (tool === "omp") return false;
  return !machine?.agent.capabilities?.interactive;
}
