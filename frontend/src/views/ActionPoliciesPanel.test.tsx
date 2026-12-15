import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { ActionPolicy } from "../api/chat";
import { actionPolicy, FakeEventSource, json, renderWithProviders, routeFetch } from "../test/fakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const FLOORED: Partial<ActionPolicy> = { hard_floor: true, allowed: ["confirm", "deny"] };

const ack = actionPolicy({ action: "ack_session" });
const answer = actionPolicy({ action: "answer_permission", description: "Let a session use a tool.", ...FLOORED });
const start = actionPolicy({ action: "start_session", policy: "deny", is_default: false, ...FLOORED });

function routes(rows: ActionPolicy[], overrides: Parameters<typeof routeFetch>[0] = {}) {
  return routeFetch({
    "GET /api/settings/action-policies": () => json(200, rows),
    ...overrides,
  });
}

const group = (action: string) => screen.findByRole("radiogroup", { name: `Policy for ${action}` });

test("the actions are grouped by the hard floor, the floor explained once", async () => {
  routes([ack, answer, start]);
  renderWithProviders("/settings/actions");

  const bookkeeping = within(await screen.findByRole("region", { name: "Bookkeeping" }));
  expect(bookkeeping.getByRole("radiogroup", { name: "Policy for ack_session" })).toBeInTheDocument();
  expect(bookkeeping.queryByRole("radiogroup", { name: "Policy for answer_permission" })).not.toBeInTheDocument();

  const reaches = within(screen.getByRole("region", { name: "Reaches into a session" }));
  expect(reaches.getByRole("radiogroup", { name: "Policy for answer_permission" })).toBeInTheDocument();
  expect(reaches.getByRole("radiogroup", { name: "Policy for start_session" })).toBeInTheDocument();
  expect(reaches.getAllByText(/Auto is locked for these/)).toHaveLength(1);
});

test("the overriding rule is stated before any choice", async () => {
  routes([ack]);
  renderWithProviders("/settings/actions");
  expect(await screen.findByText("Session text never runs anything by itself")).toBeInTheDocument();
  expect(screen.getByText(/always waits for your click, even under Auto/)).toBeInTheDocument();
});

test("each row says what the action does and whether its policy is the default or was changed", async () => {
  const changed = actionPolicy({
    action: "create_task",
    description: "Create a task in a project's queue.",
    policy: "auto",
    is_default: false,
    updated_at: new Date(Date.now() - 5 * 3_600_000).toISOString(),
    updated_by: "owner",
  });
  routes([ack, changed]);
  renderWithProviders("/settings/actions");
  expect(await screen.findByText("Create a task in a project's queue.")).toBeInTheDocument();
  expect(screen.getByText("default")).toBeInTheDocument();
  expect(screen.getByText("changed 5 h ago by you")).toBeInTheDocument();
});

test("choosing a policy saves it and shows the new choice", async () => {
  let row = ack;
  const fetchMock = routes([], {
    "GET /api/settings/action-policies": () => json(200, [row]),
    "PUT /api/settings/action-policies/ack_session": () => {
      row = { ...row, policy: "auto", is_default: false, updated_by: "owner", updated_at: new Date().toISOString() };
      return json(200, row);
    },
  });
  renderWithProviders("/settings/actions");
  const seg = within(await group("ack_session"));
  expect(seg.getByRole("radio", { name: "Confirm" })).toHaveAttribute("aria-checked", "true");

  await userEvent.click(seg.getByRole("radio", { name: "Auto" }));

  expect(fetchMock).toHaveBeenCalledWith(
    "/api/settings/action-policies/ack_session",
    expect.objectContaining({ method: "PUT", body: JSON.stringify({ policy: "auto" }) }),
  );
  await waitFor(() => expect(seg.getByRole("radio", { name: "Auto" })).toHaveAttribute("aria-checked", "true"));
  expect(await screen.findByText(/changed .* by you/)).toBeInTheDocument();
});

test("while a policy saves its group is busy and ignores further clicks", async () => {
  let finish: (response: Response) => void = () => undefined;
  const fetchMock = routes([ack], {
    "PUT /api/settings/action-policies/ack_session": () => new Promise<Response>((resolve) => (finish = resolve)),
  });
  renderWithProviders("/settings/actions");
  const seg = within(await group("ack_session"));
  await userEvent.click(seg.getByRole("radio", { name: "Deny" }));

  const busy = screen.getByRole("radiogroup", { name: "Policy for ack_session" });
  await waitFor(() => expect(busy).toHaveAttribute("aria-busy", "true"));
  // The choice is shown at once; the earlier one is not selected any more.
  expect(seg.getByRole("radio", { name: "Deny" })).toHaveAttribute("aria-checked", "true");
  await userEvent.click(seg.getByRole("radio", { name: "Auto" }));
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "PUT")).toHaveLength(1);

  finish(json(200, { ...ack, policy: "deny", is_default: false }));
  await waitFor(() => expect(busy).not.toHaveAttribute("aria-busy"));
});

test("a refused change is explained under its row and the old choice stands", async () => {
  routes([ack], {
    "PUT /api/settings/action-policies/ack_session": () => json(409, { detail: "policy is locked" }),
  });
  renderWithProviders("/settings/actions");
  const seg = within(await group("ack_session"));
  await userEvent.click(seg.getByRole("radio", { name: "Auto" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("policy is locked");
  expect(seg.getByRole("radio", { name: "Confirm" })).toHaveAttribute("aria-checked", "true");
});

test("on a desktop the locked Auto is described by the floor note and does nothing", async () => {
  const fetchMock = routes([answer]);
  renderWithProviders("/settings/actions");
  const auto = within(await group("answer_permission")).getByRole("radio", { name: "Auto" });
  expect(auto).toHaveAttribute("aria-disabled", "true");
  expect(auto).toHaveAccessibleDescription(/always wait for your click/);

  await userEvent.click(auto);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
});

test("on a phone tapping the locked Auto opens a sheet that explains why, and Got it closes it", async () => {
  stubViewport(true);
  routes([answer]);
  renderWithProviders("/settings/actions");
  const auto = within(await group("answer_permission")).getByRole("radio", { name: "Auto" });

  await userEvent.click(auto);

  const sheet = within(await screen.findByRole("dialog", { name: "Why Auto is locked" }));
  expect(sheet.getByText("answer_permission")).toBeInTheDocument();
  expect(sheet.getByText("Confirm (default)")).toBeInTheDocument();
  expect(sheet.getByText("Confirm, Deny")).toBeInTheDocument();
  await userEvent.click(sheet.getByRole("button", { name: "Got it" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(auto).toHaveFocus();
});

test("while the policies load, the groups show skeletons that say what is loading", () => {
  routes([], { "GET /api/settings/action-policies": () => new Promise<Response>(() => undefined) });
  renderWithProviders("/settings/actions");
  expect(screen.getByText("Loading the action policies")).toBeInTheDocument();
});

test("a failed load is a callout in place with Retry", async () => {
  let up = false;
  routes([], {
    "GET /api/settings/action-policies": () => (up ? json(200, [ack]) : json(500, { detail: "db down" })),
  });
  renderWithProviders("/settings/actions");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the action policies");
  up = true;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await group("ack_session")).toBeInTheDocument();
});

test("with no actions at all the page says so instead of showing only the rule", async () => {
  routes([]);
  renderWithProviders("/settings/actions");
  expect(await screen.findByText("No chat actions to set")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Bookkeeping" })).not.toBeInTheDocument();
});
