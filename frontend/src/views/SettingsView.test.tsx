import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import { kbKey } from "../kb";
import {
  aiStatus,
  actionPolicy,
  FakeEventSource,
  json,
  kbStatus,
  llmStatus,
  renderWithProviders,
  routeFetch,
} from "../test/fakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

type Routes = Parameters<typeof routeFetch>[0];

/** Every integration healthy, seven policies; a test overrides what it is about. */
function routes(overrides: Routes = {}) {
  return routeFetch({
    "GET /api/kb/status": () => json(200, kbStatus()),
    "GET /api/ai/status": () => json(200, aiStatus()),
    "GET /api/llm/status": () => json(200, llmStatus()),
    "GET /api/settings/action-policies": () =>
      json(200, Array.from({ length: 7 }, (_, i) => actionPolicy({ action: i === 0 ? "ack_session" : "create_task" }))),
    "GET /api/settings/ai-roles": () => json(200, { roles: [], models: [] }),
    ...overrides,
  });
}

/** A card is on the page from the first render (as a skeleton): wait for what it shows, not for it. */
const card = (name: string) => within(screen.getByRole("region", { name }));

test("the tabs are links to Integrations and Actions, with what each holds counted", async () => {
  routes();
  renderWithProviders("/settings");
  const tabs = screen.getByRole("navigation", { name: "Settings sections" });
  expect(within(tabs).getByRole("link", { name: /Integrations/ })).toHaveAttribute("aria-current", "page");
  expect(await within(tabs).findByRole("link", { name: "Actions 7" })).not.toHaveAttribute("aria-current");

  await userEvent.click(within(tabs).getByRole("link", { name: /Actions/ }));
  expect(await screen.findByRole("region", { name: "Bookkeeping" })).toBeInTheDocument();
  expect(within(tabs).getByRole("link", { name: /Actions/ })).toHaveAttribute("aria-current", "page");
  expect(screen.queryByRole("region", { name: "Knowledge base" })).not.toBeInTheDocument();
});

test("three cards say what each link does, as a lamp and a word", async () => {
  routes({
    "GET /api/kb/status": () => json(200, kbStatus({ browse_url: "https://kb.example/", last_poll_at: new Date().toISOString() })),
    "GET /api/llm/status": () => json(200, llmStatus({ browse_url: "https://phoenix.example/p", project: "beacon" })),
    "GET /api/ai/status": () => json(200, aiStatus({ models: ["orchestrator", "reviewer"], embed_backlog: 3 })),
  });
  renderWithProviders("/settings");

  const kb = card("Knowledge base");
  expect(await kb.findByText("in sync")).toBeInTheDocument();
  expect(kb.getByText("silverbullet · kb.example")).toBeInTheDocument();
  expect(kb.getByText("kb_search offered to agents")).toBeInTheDocument();
  expect(kb.getByRole("img", { name: "Pages read: 412 of 418 listed" })).toBeInTheDocument();
  expect(kb.getByRole("link", { name: "Open KB" })).toHaveAttribute("href", "https://kb.example/");

  const ai = card("AI endpoint");
  expect(await ai.findByText("reachable")).toBeInTheDocument();
  expect(ai.getByText("Embeddings").nextElementSibling).toHaveTextContent("embed-small · backlog 3");
  expect(ai.getByText("Models offered · 2")).toBeInTheDocument();
  expect(ai.getByText("reviewer")).toBeInTheDocument();

  const llm = card("LLM tracing");
  expect(await llm.findByText("reachable")).toBeInTheDocument();
  expect(llm.getByRole("link", { name: "Open Phoenix" })).toHaveAttribute("href", "https://phoenix.example/p");
  expect(llm.getByRole("link", { name: "LLM calls" })).toHaveAttribute("href", "/audit/llm");
});

test("a failing KB poll turns its card red and says what failed and what still works", async () => {
  routes({
    "GET /api/kb/status": () =>
      json(
        200,
        kbStatus({
          last_error: "GET https://kb.example/index.json timed out after 10 s",
          last_poll_at: new Date(Date.now() - 60_000).toISOString(),
          last_ok_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
          pages_indexed: 398,
        }),
      ),
  });
  renderWithProviders("/settings");
  const kb = card("Knowledge base");
  expect(await kb.findByText("poll failing")).toBeInTheDocument();
  expect(kb.getByText("Last poll failed 1 min ago")).toBeInTheDocument();
  expect(kb.getByText("GET https://kb.example/index.json timed out after 10 s")).toBeInTheDocument();
  expect(kb.getByText(/Agents still search the 398 pages read at the last good poll, 3 h ago/)).toBeInTheDocument();
  expect(kb.getByText("Last good poll")).toBeInTheDocument();
  // On the page from the start: read in order, not shouted over whatever the person was doing.
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("a poll that starts failing while the page is open is announced", async () => {
  let status = kbStatus();
  routes({ "GET /api/kb/status": () => json(200, status) });
  const { queryClient } = renderWithProviders("/settings");
  await card("Knowledge base").findByText("in sync");

  status = kbStatus({ last_error: "connection refused" });
  await act(() => queryClient.invalidateQueries({ queryKey: kbKey }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("connection refused");
});

test("a KB that is off says which variables turn it on", async () => {
  routes({ "GET /api/kb/status": () => json(200, kbStatus({ enabled: false, adapter: null })) });
  renderWithProviders("/settings");
  const kb = card("Knowledge base");
  expect(await kb.findByText("off")).toBeInTheDocument();
  expect(kb.getByText("BEACON_KB_URL")).toBeInTheDocument();
  expect(kb.queryByText("Pages read")).not.toBeInTheDocument();
});

test("an AI endpoint that is not configured and tracing that is off name their variables", async () => {
  routes({
    "GET /api/ai/status": () => json(200, aiStatus({ configured: false, reachable: null, models: [] })),
    "GET /api/llm/status": () => json(200, llmStatus({ configured: false, reachable: null, project: null })),
  });
  renderWithProviders("/settings");
  const ai = card("AI endpoint");
  expect(await ai.findByText("not configured")).toBeInTheDocument();
  expect(ai.getByText("BEACON_AI_BASE_URL")).toBeInTheDocument();
  const llm = card("LLM tracing");
  expect(await llm.findByText("not configured")).toBeInTheDocument();
  expect(llm.getByText("BEACON_PHOENIX_URL")).toBeInTheDocument();
});

test("an unreachable AI endpoint shows the server's detail, and Check again asks it afresh", async () => {
  let reachable = false;
  const answer = () =>
    json(200, aiStatus({ reachable, detail: reachable ? null : "connection refused by the model host" }));
  const fetchMock = routes({ "GET /api/ai/status": answer, "GET /api/ai/status?fresh=true": answer });
  renderWithProviders("/settings");
  const ai = card("AI endpoint");
  expect(await ai.findByText("unreachable")).toBeInTheDocument();
  expect(ai.getByText("connection refused by the model host")).toBeInTheDocument();

  reachable = true;
  await userEvent.click(ai.getByRole("button", { name: "Check again" }));
  await waitFor(() => expect(ai.getByText("reachable")).toBeInTheDocument());
  expect(fetchMock).toHaveBeenCalledWith("/api/ai/status?fresh=true", expect.anything());
  expect(ai.queryByText("connection refused by the model host")).not.toBeInTheDocument();
});

test("tracing that is down says so and can be checked again", async () => {
  let reachable = false;
  const answer = () =>
    json(200, llmStatus({ reachable, detail: reachable ? null : "The tracing server did not answer." }));
  const fetchMock = routes({ "GET /api/llm/status": answer, "GET /api/llm/status?fresh=true": answer });
  renderWithProviders("/settings");
  const llm = card("LLM tracing");
  expect(await llm.findByText("down")).toBeInTheDocument();
  expect(llm.getByText("The tracing server did not answer.")).toBeInTheDocument();

  reachable = true;
  await userEvent.click(llm.getByRole("button", { name: "Check again" }));
  await waitFor(() => expect(llm.getByText("reachable")).toBeInTheDocument());
  expect(fetchMock).toHaveBeenCalledWith("/api/llm/status?fresh=true", expect.anything());
});

test("a card that could not load says so in place with Retry; the others still show", async () => {
  let kbUp = false;
  routes({
    "GET /api/kb/status": () => (kbUp ? json(200, kbStatus()) : json(500, { detail: "kb status broke" })),
  });
  renderWithProviders("/settings");
  const kb = card("Knowledge base");
  expect(await kb.findByRole("alert")).toHaveTextContent("Could not read the knowledge base status");
  expect(await card("AI endpoint").findByText("reachable")).toBeInTheDocument();

  kbUp = true;
  await userEvent.click(kb.getByRole("button", { name: "Retry" }));
  expect(await kb.findByText("in sync")).toBeInTheDocument();
});

test("while the statuses load, each card holds a skeleton that says what is loading", () => {
  const pending = () => new Promise<Response>(() => undefined);
  routes({ "GET /api/kb/status": pending, "GET /api/ai/status": pending, "GET /api/llm/status": pending });
  renderWithProviders("/settings");
  expect(screen.getByText("Loading the knowledge base status")).toBeInTheDocument();
  expect(screen.getByText("Loading the AI endpoint status")).toBeInTheDocument();
  expect(screen.getByText("Loading the tracing status")).toBeInTheDocument();
});

test("on a phone a failing card comes first", async () => {
  stubViewport(true);
  routes({ "GET /api/llm/status": () => json(200, llmStatus({ reachable: false, detail: "no answer" })) });
  renderWithProviders("/settings");
  await card("LLM tracing").findByText("down");
  const first = screen.getAllByRole("region")[0];
  expect(within(first).getByRole("heading", { name: "LLM tracing" })).toBeInTheDocument();
});

test("the KB card shows the adapter, read-only writes, the pages read and the failed poll's error", async () => {
  routes({
    "GET /api/kb/status": () =>
      json(
        200,
        kbStatus({
          writes_enabled: false,
          pages_total: 120,
          pages_indexed: 9,
          last_error: "the KB answered HTTP 502",
          last_poll_at: "2026-11-28T11:59:00Z",
          last_ok_at: "2026-11-28T11:58:00Z",
        }),
      ),
  });
  renderWithProviders("/settings");
  const kb = card("Knowledge base");
  expect(await kb.findByText("silverbullet")).toBeInTheDocument();
  expect(kb.getByText("off (read-only)")).toBeInTheDocument();
  expect(kb.getByRole("img", { name: "Pages read: 9 of 120 listed" })).toBeInTheDocument();
  expect(kb.getByText("the KB answered HTTP 502")).toBeInTheDocument();
});

test("a KB link that is off explains how to turn it on instead of showing facts", async () => {
  routes({
    "GET /api/kb/status": () =>
      json(200, kbStatus({ enabled: false, adapter: null, search_enabled: false, writes_enabled: false })),
  });
  renderWithProviders("/settings");
  const kb = card("Knowledge base");
  expect(await kb.findByText(/The knowledge-base link is off/)).toBeInTheDocument();
  expect(kb.queryByText("Writes")).not.toBeInTheDocument();
});

test("a status address that is not http(s) is never a link", async () => {
  routes({
    "GET /api/kb/status": () => json(200, kbStatus({ browse_url: "javascript:alert(1)" })),
    "GET /api/llm/status": () => json(200, llmStatus({ browse_url: "file:///etc/passwd" })),
  });
  renderWithProviders("/settings");
  await card("Knowledge base").findByText("in sync");
  await card("LLM tracing").findByText("reachable");
  expect(screen.queryByRole("link", { name: "Open KB" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Open Phoenix" })).not.toBeInTheDocument();
});

test("on a phone a card that only failed to refresh, and still shows its data, does not jump the queue", async () => {
  stubViewport(true);
  let kbUp = true;
  routes({
    "GET /api/kb/status": () => (kbUp ? json(200, kbStatus()) : json(500, { detail: "kb broke" })),
    "GET /api/llm/status": () => json(200, llmStatus({ reachable: false, detail: "no answer" })),
  });
  const { queryClient } = renderWithProviders("/settings");
  await card("Knowledge base").findByText("in sync");

  kbUp = false;
  await act(() => queryClient.invalidateQueries({ queryKey: kbKey }));

  // The stale KB card still shows its data; the real failure (tracing) stays first.
  await waitFor(() => expect(queryClient.getQueryState(["kb", "status"])?.status).toBe("error"));
  const first = screen.getAllByRole("region")[0];
  expect(within(first).getByRole("heading", { name: "LLM tracing" })).toBeInTheDocument();
});
