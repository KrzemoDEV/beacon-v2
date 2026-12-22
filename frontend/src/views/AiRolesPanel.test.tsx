import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { AiRole, AiRoles } from "../api/chat";
import {
  FakeEventSource,
  json,
  renderWithProviders,
  routeFetch,
} from "../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

function role(overrides: Partial<AiRole>): AiRole {
  return {
    role_id: "summarizer",
    label: "Summarizer",
    description: "One-line alert texts.",
    builtin: true,
    fixed: false,
    orchestrator: false,
    can_orchestrate: true,
    model: null,
    effective_model: "fast",
    models: ["main", "strong"],
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

const orchestrator = role({
  role_id: "orchestrator",
  orchestrator: true,
  effective_model: "main",
  description: "Chat.",
});
const summarizer = role({});

function routes(
  data: AiRoles,
  overrides: Parameters<typeof routeFetch>[0] = {},
) {
  return routeFetch({
    "GET /api/settings/ai-roles": () => json(200, data),
    ...overrides,
  });
}

test("each role shows the model it runs on and whether that is the default", async () => {
  routes({ roles: [orchestrator, summarizer], models: ["main", "strong"] });
  renderWithProviders("/settings/ai");
  expect(
    await screen.findByText("orchestrator · runs on main (default)"),
  ).toBeInTheDocument();
  expect(screen.getByText("runs on fast (default)")).toBeInTheDocument();
});

test("choosing a model for a role saves it; Default sends null", async () => {
  const fetchMock = routes(
    { roles: [orchestrator, summarizer], models: ["main", "strong"] },
    {
      "PATCH /api/settings/ai-roles/summarizer": () =>
        json(200, {
          roles: [orchestrator, summarizer],
          models: ["main", "strong"],
        }),
    },
  );
  renderWithProviders("/settings/ai");
  const select = await screen.findByRole("combobox", {
    name: "Model for summarizer",
  });
  await userEvent.selectOptions(select, "strong");
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/settings/ai-roles/summarizer",
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({ model: "strong" }),
      }),
    ),
  );
});

test("a custom role can be added, made orchestrator and deleted; the orchestrator has neither button", async () => {
  const custom = role({
    role_id: "planner",
    label: "Planner",
    builtin: false,
    description: "",
  });
  const fetchMock = routes(
    { roles: [orchestrator, custom], models: ["main"] },
    {
      "POST /api/settings/ai-roles": () =>
        json(201, { roles: [orchestrator, custom], models: ["main"] }),
      "PATCH /api/settings/ai-roles/planner": () =>
        json(200, { roles: [orchestrator, custom], models: ["main"] }),
    },
  );
  renderWithProviders("/settings/ai");
  await screen.findByText("planner");
  // Only the orchestrator row lacks "Make orchestrator"; only the custom, non-orchestrator row has Delete.
  expect(
    screen.getAllByRole("button", { name: "Make orchestrator" }),
  ).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);

  await userEvent.click(
    screen.getByRole("button", { name: "Make orchestrator" }),
  );
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/settings/ai-roles/planner",
      expect.objectContaining({ body: JSON.stringify({ orchestrator: true }) }),
    ),
  );

  await userEvent.type(screen.getByLabelText("Role id"), "triage");
  await userEvent.click(screen.getByRole("button", { name: "Add role" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/settings/ai-roles",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          role_id: "triage",
          description: "",
          label: "triage",
          model: null,
        }),
      }),
    ),
  );
});

test("the reviewer picks from the review endpoint's models and cannot be the orchestrator", async () => {
  const reviewer = role({
    role_id: "reviewer",
    description: "Reviews pull requests.",
    can_orchestrate: false,
    effective_model: "review-small",
    models: ["review-small", "review-big"],
  });
  const fetchMock = routes(
    { roles: [orchestrator, reviewer], models: ["main"] },
    {
      "PATCH /api/settings/ai-roles/reviewer": () =>
        json(200, { roles: [orchestrator, reviewer], models: ["main"] }),
    },
  );
  renderWithProviders("/settings/ai");
  const select = await screen.findByRole("combobox", { name: "Model for reviewer" });
  expect(screen.queryByRole("button", { name: "Make orchestrator" })).not.toBeInTheDocument();
  await userEvent.selectOptions(select, "review-big");
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/settings/ai-roles/reviewer",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ model: "review-big" }) }),
    ),
  );
});

test("a refusal is written under the row", async () => {
  routes(
    { roles: [orchestrator, summarizer], models: ["main", "strong"] },
    {
      "PATCH /api/settings/ai-roles/summarizer": () =>
        json(422, { detail: "'strong' is not one of the offered models" }),
    },
  );
  renderWithProviders("/settings/ai");
  await userEvent.selectOptions(
    await screen.findByRole("combobox", { name: "Model for summarizer" }),
    "strong",
  );
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});
