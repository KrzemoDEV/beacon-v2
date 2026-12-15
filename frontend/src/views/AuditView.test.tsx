import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import {
  FakeEventSource,
  auditCounts,
  json,
  llmStatus,
  renderWithProviders,
  routeFetch,
} from "../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const EMPTY_LOG = {
  "GET /api/audit?limit=50": () => json(200, []),
  "GET /api/audit/counts": () => json(200, auditCounts()),
};

test("the Audit page has an Audit log tab and an LLM calls tab, the log first", async () => {
  routeFetch({ ...EMPTY_LOG, "GET /api/llm/status": () => json(200, llmStatus({ configured: false })) });
  const { router } = renderWithProviders("/audit");
  const tabs = screen.getByRole("navigation", { name: "Audit sections" });
  expect(
    within(tabs)
      .getAllByRole("link")
      .map((link) => link.textContent),
  ).toEqual(["Audit log", "LLM calls"]);
  expect(within(tabs).getByRole("link", { name: "Audit log" })).toHaveAttribute("aria-current", "page");
  expect(within(tabs).getByRole("link", { name: "LLM calls" })).not.toHaveAttribute("aria-current");
  await screen.findByText("Nothing has been recorded yet");

  await userEvent.click(within(tabs).getByRole("link", { name: "LLM calls" }));

  expect(router.state.location.pathname).toBe("/audit/llm");
  expect(await screen.findByText("LLM tracing is off")).toBeInTheDocument();
  expect(within(tabs).getByRole("link", { name: "LLM calls" })).toHaveAttribute("aria-current", "page");
  expect(within(tabs).getByRole("link", { name: "Audit log" })).not.toHaveAttribute("aria-current");
  expect(screen.queryByText("Nothing has been recorded yet")).toBeNull();
});

test("the sidebar's Audit item and the page title stay active on the LLM calls tab", async () => {
  routeFetch({ "GET /api/llm/status": () => json(200, llmStatus({ configured: false })) });
  renderWithProviders("/audit/llm");
  await screen.findByText("LLM tracing is off");

  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: "Audit" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("heading", { level: 1, name: "Audit" })).toBeInTheDocument();
});

test("each tab asks only for its own data", async () => {
  const log = routeFetch(EMPTY_LOG);
  const first = renderWithProviders("/audit");
  await screen.findByText("Nothing has been recorded yet");
  expect(log.mock.calls.some(([url]) => String(url).startsWith("/api/llm"))).toBe(false);
  first.unmount();

  const llm = routeFetch({ "GET /api/llm/status": () => json(200, llmStatus({ configured: false })) });
  renderWithProviders("/audit/llm");
  await screen.findByText("LLM tracing is off");
  expect(llm.mock.calls.some(([url]) => String(url).startsWith("/api/audit"))).toBe(false);
});
