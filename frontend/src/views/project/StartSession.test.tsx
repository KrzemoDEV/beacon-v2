import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FakeEventSource, json, machine, project, renderWithProviders } from "../../test/fakes";
import { callsTo, serveProject } from "./projectKit";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const studio = machine({
  name: "studio",
  agent: { enabled: true, available: true, state: "connected", capabilities: { headless: true, interactive: true, omp: "19.6.1" } },
});

async function openDialog() {
  const user = userEvent.setup();
  renderWithProviders("/projects/demo");
  await user.click(await screen.findByRole("button", { name: "Start session" }));
  return { user, dialog: await screen.findByRole("dialog", { name: "Start a session" }) };
}

test("Start session queues an OMP session with the chosen machine, tool and prompt, never a folder", async () => {
  const calls = serveProject({
    routes: {
      "GET /api/machines": () => [studio],
      "POST /api/projects/demo/sessions": () => json(202, { action_id: "a1", kind: "start_session", state: "queued" }),
    },
  });
  const { user, dialog } = await openDialog();

  await user.click(within(dialog).getByRole("button", { name: /Tool/ }));
  await user.click(await screen.findByRole("option", { name: "OMP" }));
  await user.type(within(dialog).getByRole("textbox", { name: "First prompt" }), "Fix the flaky test");
  await user.click(within(dialog).getByRole("button", { name: "Start OMP" }));

  await waitFor(() => expect(callsTo(calls, "POST", "/api/projects/demo/sessions")).toHaveLength(1));
  expect(callsTo(calls, "POST", "/api/projects/demo/sessions")[0]!.body).toEqual({
    machine: "studio",
    tool: "omp",
    prompt: "Fix the flaky test",
  });
  expect(await within(dialog).findByText("Queued")).toBeInTheDocument();
});

test("a refusal is shown in the dialog and nothing is claimed as queued", async () => {
  serveProject({
    routes: {
      "GET /api/machines": () => [studio],
      "POST /api/projects/demo/sessions": () => json(409, { detail: "no folder known for project 'demo' on studio" }),
    },
  });
  const { user, dialog } = await openDialog();

  await user.click(within(dialog).getByRole("button", { name: "Start Claude Code" }));

  expect(await within(dialog).findByRole("alert")).toHaveTextContent("no folder known for project 'demo' on studio");
  expect(within(dialog).queryByText("Queued")).not.toBeInTheDocument();
});

test("without a machine that can start one the dialog says so", async () => {
  serveProject({ routes: { "GET /api/machines": () => [machine()] } });
  const { dialog } = await openDialog();
  expect(within(dialog).getByText("No machine can start a session")).toBeInTheDocument();
});

test("an archived project has no Start session", async () => {
  serveProject({
    project: project({ archived_at: "2026-11-22T00:00:00Z" }),
    routes: { "GET /api/machines": () => [studio] },
  });
  renderWithProviders("/projects/demo");
  await screen.findByRole("button", { name: "Unarchive" });
  expect(screen.queryByRole("button", { name: "Start session" })).not.toBeInTheDocument();
});
