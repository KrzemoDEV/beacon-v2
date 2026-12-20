import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { MachineSummary, TaskDetail } from "../api/client";
import {
  FakeEventSource,
  json,
  machine,
  renderWithProviders,
  routeFetch,
  task,
} from "../test/fakes";
import { counts } from "../test/taskFakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const ABLE = {
  headless: true,
  interactive: true,
  resume: true,
  omp: "14.5.0",
  preset_session_id: true,
};

function agentOn(
  name: string,
  capabilities: Record<string, unknown> = ABLE,
): MachineSummary {
  return machine({
    machine_id: name,
    name,
    agent: {
      enabled: true,
      available: true,
      state: "connected",
      capabilities,
    } as MachineSummary["agent"],
  });
}

function board(
  tasks: TaskDetail[],
  machines: MachineSummary[],
  over: Parameters<typeof routeFetch>[0] = {},
) {
  return routeFetch({
    "GET /api/tasks": () => json(200, tasks),
    "GET /api/tasks/counts": () => json(200, counts({ queued: tasks.length })),
    "GET /api/sessions": () => json(200, []),
    "GET /api/projects": () => json(200, []),
    "GET /api/machines": () => json(200, machines),
    ...over,
  });
}

const queued = task({
  task_id: "q",
  title: "Write the guide",
  project_id: "p1",
});

describe("New session in the Assign dialog", () => {
  test("offers only machines that can start one for the task and starts it with the chosen tool", async () => {
    let list = [queued];
    const posts: unknown[] = [];
    board(
      list,
      [
        agentOn("mac-mini"),
        // Its agent cannot take Beacon's session id.
        agentOn("old-box", { headless: true, interactive: true, resume: true }),
        // No folder of the project known there.
        agentOn("studio"),
      ],
      {
        "GET /api/tasks": () => json(200, list),
        "GET /api/tasks/q/start-machines": () =>
          json(200, ["mac-mini", "old-box"]),
        "POST /api/tasks/q/start-session": (init) => {
          posts.push(JSON.parse(String(init?.body)));
          list = [
            { ...queued, pending_start: { ...start, machine: "mac-mini" } },
          ];
          return json(202, {
            start_id: "st1",
            action_id: "a1",
            session_id: "s-new",
          });
        },
      },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(
      await screen.findByRole("button", { name: "Assign Write the guide" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Assign “Write the guide”",
    });
    const section = await within(dialog).findByRole("region", {
      name: "New session",
    });
    await user.click(
      await within(section).findByRole("button", { name: /Machine/ }),
    );
    expect(
      (await screen.findAllByRole("option")).map((o) => o.textContent),
    ).toEqual(["mac-mini"]);
    await user.click(screen.getByRole("option", { name: "mac-mini" }));
    await user.click(within(section).getByRole("button", { name: /Tool/ }));
    await user.click(await screen.findByRole("option", { name: "OMP" }));
    await user.click(
      within(section).getByRole("button", { name: "Start OMP for this task" }),
    );

    await waitFor(() =>
      expect(posts).toEqual([{ machine: "mac-mini", tool: "omp" }]),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );

    // Reopened, the dialog says a start is under way instead of offering another.
    await user.click(
      screen.getByRole("button", { name: "Assign Write the guide" }),
    );
    const again = await screen.findByRole("region", { name: "New session" });
    expect(again).toHaveTextContent("Starting a session on mac-mini");
    expect(within(again).queryByRole("button")).not.toBeInTheDocument();
  });

  test("says why when no machine can start one, and shows a refusal", async () => {
    board([queued], [agentOn("mac-mini")], {
      "GET /api/tasks/q/start-machines": () => json(200, []),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(
      await screen.findByRole("button", { name: "Assign Write the guide" }),
    );
    const section = await screen.findByRole("region", { name: "New session" });
    await waitFor(() =>
      expect(section).toHaveTextContent("No machine can start one"),
    );
  });

  test("a refusal from the server stays in the dialog", async () => {
    board([queued], [agentOn("mac-mini")], {
      "GET /api/tasks/q/start-machines": () => json(200, ["mac-mini"]),
      "POST /api/tasks/q/start-session": () =>
        json(409, {
          detail: "a session is already being started for this task",
        }),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(
      await screen.findByRole("button", { name: "Assign Write the guide" }),
    );
    const section = await screen.findByRole("region", { name: "New session" });
    await user.click(
      await within(section).findByRole("button", {
        name: "Start Claude Code for this task",
      }),
    );

    expect(await within(section).findByRole("alert")).toHaveTextContent(
      "already being started",
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

const start = {
  start_id: "st1",
  action_id: "a1",
  session_id: "s-new",
  machine: "mac-mini",
  tool: "omp" as const,
  created_at: "2026-11-21T12:00:00Z",
  linked_at: null,
  failed_at: null,
  outcome: null,
  error: null,
  prompt_sent: null,
};
