import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, type RouteObject } from "react-router";
import { RouterProvider } from "react-router/dom";
import { afterEach, beforeEach, describe, vi } from "vitest";
import type { SessionSummary } from "./api/client";
import { DetailHeader } from "./components/ui";
import { PanelLayout } from "./PanelLayout";
import { taskSpecKey } from "./taskSpecs";
import { tldrKey } from "./tldr";
import {
  FakeEventSource,
  health,
  json,
  machine,
  renderWithProviders,
  routeFetch,
  session,
} from "./test/fakes";
import { sessionStats } from "./test/sessionFakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const frame = (s: SessionSummary) => ({ type: "session", session: s });
const secondsAgo = (s: number) => new Date(Date.now() - s * 1000).toISOString();
const systemStatus = () => screen.getByRole("region", { name: "System status" });

test("the root path redirects to the board", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, [session({ machine: "studio" })]) });
  const { router } = renderWithProviders("/");
  expect(await screen.findByText("studio")).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/sessions");
});

test("an unknown path says so inside the shell, names the path and lights no page", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  renderWithProviders("/settings/tokens");

  // The shell is there: the title is the page's h1, and the way out is a link to Sessions.
  const title = screen.getByRole("heading", { level: 1, name: "Page not found" });
  expect(await screen.findByText("This page does not exist")).toBeInTheDocument();
  expect(screen.getByText("/settings/tokens")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Go to Sessions" })).toHaveAttribute("href", "/sessions");
  // Focus is on the title, so a screen reader starts there and not at the link that was clicked.
  expect(title).toHaveFocus();
  // No page of the navigation is the current one.
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(nav.querySelector('[aria-current="page"]')).toBeNull();
  // Nothing to go back to when the link was opened directly.
  expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
});

test("Back on the not-found page returns to the page the person came from", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  const { router } = renderWithProviders("/sessions");
  await act(() => router.navigate("/nope"));

  await userEvent.click(await screen.findByRole("button", { name: "Back" }));
  expect(router.state.location.pathname).toBe("/sessions");
});

test("the sidebar groups the pages, marks the current one and the page header names it", async () => {
  routeFetch({ "GET /api/machines": () => json(200, []) });
  renderWithProviders("/machines");
  await screen.findByRole("button", { name: "Add machine" });

  const links = (group: string) =>
    within(screen.getByRole("list", { name: group }))
      .getAllByRole("link")
      .map((link) => link.textContent);
  expect(links("Monitor")).toEqual(["Sessions", "Tasks", "Pull requests", "Machines", "Projects"]);
  expect(links("Orchestrate")).toEqual(["Chat", "Review"]);
  expect(links("System")).toEqual(["Audit", "Settings"]);

  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: "Machines" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(within(nav).getByRole("link", { name: "Tasks" })).not.toHaveAttribute("aria-current");
  // Exactly one link is current.
  expect(nav.querySelectorAll('[aria-current="page"]')).toHaveLength(1);

  // The header: the section as a kicker over the page's title, which is the page's one h1.
  const top = screen.getByRole("banner");
  expect(within(top).getByText("Monitor")).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Machines"]);
});

test("a page below a section keeps the section active in the sidebar and the header", async () => {
  routeFetch({});
  renderWithProviders("/settings/actions");
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: "Settings" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(within(screen.getByRole("banner")).getByText("System")).toBeInTheDocument();
});

/** The shell with routes of the test's own: for a route handle, which the real routes do not use yet. */
function renderRoutes(children: RouteObject[], path: string) {
  const router = createMemoryRouter([{ element: <PanelLayout onLoggedOut={() => {}} />, children }], {
    initialEntries: [path],
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

test("a page that draws its own h1 leaves the shell with none: one h1 per page", async () => {
  routeFetch({});
  renderRoutes(
    [
      {
        path: "/sessions/:sessionId",
        element: <DetailHeader tone="waiting" title="studio" subtitle="billing-api" />,
        handle: { ownsHeading: true, title: "Session" },
      },
    ],
    "/sessions/s1",
  );

  const headings = screen.getAllByRole("heading", { level: 1 });
  expect(headings.map((h) => h.textContent)).toEqual(["studio / billing-api"]);
  // The shell still says where this is, as text: the kind of page, and the section it is in. (The
  // DetailHeader is a <header> too. Inside <main> it is not a banner landmark, but jsdom's role
  // table counts every <header>, so the shell's, which comes first, is picked by position.)
  const top = screen.getAllByRole("banner")[0];
  expect(within(top).getByText("Session")).toBeInTheDocument();
  expect(within(top).getByText("Monitor · Sessions")).toBeInTheDocument();
  expect(within(top).queryByRole("heading")).toBeNull();
  // The page is still inside Sessions in the navigation.
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: "Sessions" })).toHaveAttribute("aria-current", "page");
});

test("the badges count what needs you: sessions, open tasks, proposals waiting for review", async () => {
  routeFetch({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "a", status: "waiting", alerting: true }),
        session({ session_id: "b", status: "error", alerting: true }),
        session({ session_id: "c" }),
      ]),
    // Open = everything that is not done, cancelled or failed: 2 + 1 + 3 + 1 + 2.
    "GET /api/tasks/counts": () =>
      json(200, {
        by_project: [],
        by_status: {
          queued: 2,
          assigned: 1,
          in_progress: 3,
          blocked: 1,
          review: 2,
          done: 40,
          failed: 5,
          cancelled: 7,
        },
      }),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 3, default_partition_rows: 0 }),
  });
  renderWithProviders("/sessions");

  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(await within(nav).findByRole("link", { name: "Sessions 2 need you" })).toBeInTheDocument();
  expect(await within(nav).findByRole("link", { name: "Tasks 9 open" })).toBeInTheDocument();
  expect(await within(nav).findByRole("link", { name: "Review 3 proposals and ADRs waiting for you" })).toBeInTheDocument();
  // What needs you is in the signal colour; the count of open tasks is neutral.
  expect(within(nav).getByRole("link", { name: "Sessions 2 need you" })).toHaveAttribute("data-badge", "accent");
  expect(within(nav).getByRole("link", { name: "Review 3 proposals and ADRs waiting for you" })).toHaveAttribute(
    "data-badge",
    "accent",
  );
  expect(within(nav).getByRole("link", { name: "Tasks 9 open" })).not.toHaveAttribute("data-badge");
  // A page with nothing to count has no badge.
  expect(within(nav).getByRole("link", { name: "Chat" })).toBeInTheDocument();
  // The header repeats the sessions count, as a way to the board.
  const top = screen.getByRole("banner");
  expect(within(top).getByRole("link", { name: "2 need you" })).toHaveAttribute("href", "/sessions");
  await vi.waitFor(() => expect(document.title).toBe("(2) Sessions · Beacon"));
});

test("the need-you count is the server's true one when the list holds only the newest sessions", async () => {
  // The page's list is capped; the tiles read the server's count, so the badge, the header and the
  // tab title must agree with them.
  routeFetch({
    "GET /api/sessions": () => json(200, [session({ session_id: "a", status: "waiting", alerting: true })]),
    "GET /api/sessions/stats": () => json(200, sessionStats({ alerting: 600, by_status: { working: 0, ready: 0, waiting: 600, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/machines");

  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(await within(nav).findByRole("link", { name: "Sessions 600 need you" })).toBeInTheDocument();
  expect(within(screen.getByRole("banner")).getByRole("link", { name: "600 need you" })).toBeInTheDocument();
  await vi.waitFor(() => expect(document.title).toBe("(600) Machines · Beacon"));
});

test("nothing to count shows no badge and no need-you pill", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 0, default_partition_rows: 0 }),
  });
  renderWithProviders("/sessions");
  await screen.findByRole("cell", { name: /working/ }); // the monitor row; the strip and Needs you repeat the word
  expect(screen.getByRole("link", { name: "Sessions" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Review" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Tasks" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /need you/ })).toBeNull();
});

test("the system status shows a healthy backend", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/health": () => json(200, health({ worker_seen_at: secondsAgo(6) })),
    "GET /api/machines": () =>
      json(200, [
        machine({ machine_id: "m1", last_seen_at: secondsAgo(60) }),
        machine({ machine_id: "m2", last_seen_at: secondsAgo(3 * 3600) }),
        // A revoked machine is not counted at all.
        machine({ machine_id: "m3", revoked_at: secondsAgo(60), last_seen_at: secondsAgo(60) }),
      ]),
    "GET /api/ai/status": () => json(200, { configured: true, reachable: true, models: [] }),
  });
  renderWithProviders("/sessions");
  act(() => FakeEventSource.latest().emit("hello", {}));

  const status = systemStatus();
  expect(await within(status).findByText("Beacon 2.0.0.dev0")).toBeInTheDocument();
  expect(status).toHaveTextContent(/Live updates\s*live/);
  expect(status).toHaveTextContent(/Database\s*ok/);
  expect(status).toHaveTextContent(/Worker\s*\d+ s ago/);
  expect(await within(status).findByText("1 / 2")).toBeInTheDocument();
  expect(await within(status).findByText("reachable")).toBeInTheDocument();
  expect(status).toHaveTextContent(/AI endpoint\s*reachable/);
});

test("the system status says what it could not reach, without breaking the page", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, [session({ machine: "studio" })]),
    // /api/health answers 503 exactly when the database is down.
    "GET /api/health": () => json(503, { status: "degraded" }),
    "GET /api/machines": () => json(500, { detail: "boom" }),
    "GET /api/ai/status": () => json(200, { configured: true, reachable: false, models: [] }),
  });
  renderWithProviders("/sessions");

  // The page itself is unaffected.
  expect(await screen.findByText("studio")).toBeInTheDocument();
  const status = systemStatus();
  expect(await within(status).findByText("Beacon, version unknown")).toBeInTheDocument();
  await vi.waitFor(() => expect(status).toHaveTextContent(/Database\s*unreachable/));
  expect(status).toHaveTextContent(/Worker\s*unknown/);
  expect(status).toHaveTextContent(/Machines\s*unknown/);
  await vi.waitFor(() => expect(status).toHaveTextContent(/AI endpoint\s*unreachable/));
});

test("an AI endpoint that is not configured reads as off", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/ai/status": () => json(200, { configured: false, reachable: null, models: [] }),
  });
  renderWithProviders("/sessions");
  const status = systemStatus();
  await vi.waitFor(() => expect(status).toHaveTextContent(/AI endpoint\s*off/));
});

test("the Live pill and the status follow the stream: connecting, live, reconnecting", async () => {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
  });
  const onLoggedOut = vi.fn();
  renderWithProviders("/sessions", { onLoggedOut });
  const top = screen.getByRole("banner");
  const status = systemStatus();
  expect(within(top).getByText("Connecting")).toBeInTheDocument();
  expect(status).toHaveTextContent(/Live updates\s*connecting/);

  act(() => FakeEventSource.latest().emit("hello", {}));
  expect(within(top).getByText("Live")).toBeInTheDocument();
  expect(status).toHaveTextContent(/Live updates\s*live/);

  const meCalls = () => fetchMock.mock.calls.filter(([url]) => url === "/api/auth/me").length;
  const askedBefore = meCalls();
  act(() => FakeEventSource.latest().onerror?.());
  expect(within(top).getByText("Reconnecting")).toBeInTheDocument();
  expect(status).toHaveTextContent(/Live updates\s*reconnecting/);
  // Still logged in: a network blip does not log out. A negative check passes at once unless it
  // waits for the answer it is about: the stream error makes the panel ask /api/auth/me, so wait
  // for that call, let its answer be handled, and only then look.
  await vi.waitFor(() => expect(meCalls()).toBeGreaterThan(askedBefore));
  await act(() => new Promise<void>((resolve) => setTimeout(resolve, 0)));
  expect(onLoggedOut).not.toHaveBeenCalled();
});

test("a stream error with an expired login logs out", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: false }),
  });
  const onLoggedOut = vi.fn();
  renderWithProviders("/sessions", { onLoggedOut });
  act(() => FakeEventSource.latest().onerror?.());
  await vi.waitFor(() => expect(onLoggedOut).toHaveBeenCalled());
});

test("Log out ends the session", async () => {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, []),
    "POST /api/auth/logout": () => json(204, null),
  });
  const onLoggedOut = vi.fn();
  renderWithProviders("/sessions", { onLoggedOut });
  await userEvent.click(screen.getByRole("button", { name: "Log out" }));
  await vi.waitFor(() => expect(onLoggedOut).toHaveBeenCalled());
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/logout", expect.anything());
});

test("a session frame updates the board while on the machines page", async () => {
  let onServer = session();
  routeFetch({
    "GET /api/sessions": () => json(200, [onServer]),
    "GET /api/machines": () => json(200, []),
  });
  const { queryClient } = renderWithProviders("/sessions");
  await screen.findByRole("cell", { name: /working/ }); // the monitor row; the strip and Needs you repeat the word
  await userEvent.click(screen.getByRole("link", { name: "Machines" }));
  await screen.findByRole("button", { name: "Add machine" });

  const waiting = session({ status: "waiting", alerting: true });
  onServer = waiting; // what a refetch on returning to the board will see
  act(() => FakeEventSource.latest().emit("session", frame(waiting)));
  // The frame went straight into the cache while the board was not on screen.
  expect(queryClient.getQueryData(["sessions"])).toEqual([waiting]);

  // The title and the badge follow the stream on a page that does not show the board...
  await vi.waitFor(() => expect(document.title).toBe("(1) Machines · Beacon"));
  // ...and the board is current when we go back, with the one stream still open.
  await userEvent.click(screen.getByRole("link", { name: "Sessions 1 need you" }));
  expect(await screen.findByRole("cell", { name: /waiting/ })).toBeInTheDocument();
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(FakeEventSource.latest().closed).toBe(false);
});

test("a frame for a session that lost its project removes it from the list", async () => {
  const kept = session({ session_id: "kept", machine: "studio" });
  const unlinked = session({ session_id: "gone", machine: "laptop" });
  routeFetch({ "GET /api/sessions": () => json(200, [kept, unlinked]) });
  const { queryClient } = renderWithProviders("/sessions");
  expect(await screen.findByText("laptop")).toBeInTheDocument();

  act(() =>
    FakeEventSource.latest().emit("session", frame({ ...unlinked, project_id: null })),
  );

  expect(queryClient.getQueryData<SessionSummary[]>(["sessions"])).toEqual([kept]);
  await vi.waitFor(() => expect(screen.queryByText("laptop")).not.toBeInTheDocument());
  expect(screen.getByText("studio")).toBeInTheDocument();
});

test("resync reloads what is on screen", async () => {
  let machineName = "studio";
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, [session({ machine: machineName })]),
  });
  renderWithProviders("/sessions");
  await screen.findByText("studio");
  const loads = () => fetchMock.mock.calls.filter(([url]) => url === "/api/sessions").length;
  const before = loads();

  machineName = "laptop";
  act(() => FakeEventSource.latest().emit("resync", { type: "resync" }));

  expect(await screen.findByText("laptop")).toBeInTheDocument();
  expect(loads()).toBeGreaterThan(before);
});

test("hello reloads, and unknown frames are ignored", async () => {
  const fetchMock = routeFetch({ "GET /api/sessions": () => json(200, [session()]) });
  renderWithProviders("/sessions");
  await screen.findByRole("cell", { name: /working/ }); // the monitor row; the strip and Needs you repeat the word
  const loads = () => fetchMock.mock.calls.filter(([url]) => url === "/api/sessions").length;

  act(() => FakeEventSource.latest().emit("something-new", { type: "something-new" }));
  const afterUnknown = loads();
  expect(screen.getByRole("cell", { name: /working/ })).toBeInTheDocument();

  act(() => FakeEventSource.latest().emit("hello", {}));
  await vi.waitFor(() => expect(loads()).toBeGreaterThan(afterUnknown));
});

test("a machine frame re-reads the machines and nothing else", async () => {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/machines": () => json(200, []),
  });
  renderWithProviders("/machines");
  await screen.findByRole("button", { name: "Add machine" });
  const loads = (path: string) => fetchMock.mock.calls.filter(([url]) => url === path).length;
  const machines = loads("/api/machines");
  const sessions = loads("/api/sessions");

  act(() => FakeEventSource.latest().emit("machine", { type: "machine", machine_id: "m1", change: "enrolled" }));

  await vi.waitFor(() => expect(loads("/api/machines")).toBeGreaterThan(machines));
  expect(loads("/api/sessions")).toBe(sessions);
});

test("a task_spec frame invalidates the spec it names; one without an id, every spec", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  const { queryClient } = renderWithProviders("/sessions");
  queryClient.setQueryData(taskSpecKey("sp1"), { spec_id: "sp1" });
  queryClient.setQueryData(taskSpecKey("sp2"), { spec_id: "sp2" });
  const invalidated = (id: string) => queryClient.getQueryState(taskSpecKey(id))?.isInvalidated;

  act(() => FakeEventSource.latest().emit("task_spec", { type: "task_spec", spec_id: "sp1", status: "ready" }));
  await vi.waitFor(() => expect(invalidated("sp1")).toBe(true));
  expect(invalidated("sp2")).toBe(false);

  act(() => FakeEventSource.latest().emit("task_spec", { type: "task_spec" }));
  await vi.waitFor(() => expect(invalidated("sp2")).toBe(true));
});

test("a tldr frame invalidates the summary it names; a frame about a text, every summary", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  const { queryClient } = renderWithProviders("/sessions");
  const invalidated = (id: string) => queryClient.getQueryState(tldrKey(id))?.isInvalidated;
  queryClient.setQueryData(tldrKey("a"), {});
  queryClient.setQueryData(tldrKey("b"), {});

  act(() => FakeEventSource.latest().emit("tldr", { type: "tldr", tldr_id: "a", status: "done" }));
  await vi.waitFor(() => expect(invalidated("a")).toBe(true));
  expect(invalidated("b")).toBe(false);

  // The text may have changed: the server says whether a summary is out of date.
  for (const [type, data] of [["task", {}], ["task_spec", { spec_id: "x" }], ["pull", { pull_ids: [] }], ["ledger", {}], ["kb", { event: "adr_draft" }]] as const) {
    queryClient.setQueryData(tldrKey("b"), {});
    act(() => FakeEventSource.latest().emit(type, { type, ...data }));
    await vi.waitFor(() => expect(invalidated("b")).toBe(true));
  }
});

test("a task frame re-reads the board and the open-task count", async () => {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/tasks/counts": () => json(200, { by_project: [], by_status: { queued: 1, assigned: 0, in_progress: 0, blocked: 0, review: 0, done: 0, failed: 0, cancelled: 0 } }),
  });
  renderWithProviders("/sessions");
  const nav = screen.getByRole("navigation", { name: "Main" });
  await within(nav).findByRole("link", { name: "Tasks 1 open" });
  const loads = () => fetchMock.mock.calls.filter(([url]) => url === "/api/tasks/counts").length;
  const before = loads();

  act(() => FakeEventSource.latest().emit("task", { type: "task", task_id: "t1" }));
  await vi.waitFor(() => expect(loads()).toBeGreaterThan(before));
});

test("while the stream reconnects the page says the data may be old, and stops saying it on hello", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  renderWithProviders("/sessions");
  act(() => FakeEventSource.latest().emit("hello", {}));
  expect(screen.queryByText(/What you see may be old/)).toBeNull();

  act(() => FakeEventSource.latest().onerror?.());
  expect(await screen.findByText(/What you see may be old/)).toBeInTheDocument();
  expect(within(screen.getByRole("main")).getByText("Reconnecting")).toBeInTheDocument();

  act(() => FakeEventSource.latest().emit("hello", {}));
  expect(screen.queryByText(/What you see may be old/)).toBeNull();
});

test("an agent frame re-reads the machines, which carry the agent's state", async () => {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/machines": () => json(200, []),
  });
  renderWithProviders("/machines");
  await screen.findByRole("button", { name: "Add machine" });
  const loads = () => fetchMock.mock.calls.filter(([url]) => url === "/api/machines").length;
  const before = loads();

  act(() => FakeEventSource.latest().emit("agent", { type: "agent", machine_id: "m1", change: "connected" }));
  await vi.waitFor(() => expect(loads()).toBeGreaterThan(before));
});

// The frames that were handled before the shell was redone and had no test of their own: each
// marks the queries of its family for a re-read (ids only, so the whole family).
test.each([
  ["ledger", { type: "ledger", project: "demo" }, ["ledger", "health"]],
  ["kb", { type: "kb", change: "sync" }, ["kb", "status"]],
  ["chat", { type: "chat", conversation_id: "c1" }, ["chat", "conversations"]],
  ["proposal", { type: "proposal", conversation_id: "c1" }, ["chat", "conversations"]],
  ["session_message", { type: "session_message", session_id: "s1" }, ["session-messages", "s1"]],
])("a %s frame marks its queries for a re-read", async (kind, data, key) => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  const { queryClient } = renderWithProviders("/sessions");
  queryClient.setQueryData(key, []);
  expect(queryClient.getQueryState(key)?.isInvalidated).toBe(false);

  act(() => FakeEventSource.latest().emit(kind, data));
  await vi.waitFor(() => expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true));
});

describe("a stream the browser gave up on", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  const streams = () => FakeEventSource.instances;

  test("is opened again after 2 s, then 4 s, and the backoff starts over once it says hello", async () => {
    routeFetch({
      "GET /api/sessions": () => json(200, []),
      "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    });
    renderWithProviders("/sessions");
    act(() => streams()[0].emit("hello", {}));

    // An HTTP error answer: the browser closes the stream and does not retry.
    act(() => streams()[0].fail(true));
    expect(streams()).toHaveLength(1);
    expect(await screen.findByText(/What you see may be old/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(1_900));
    expect(streams()).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(streams()).toHaveLength(2);
    expect(streams()[0].closed).toBe(true);

    // The server is still away: the next wait is twice as long.
    act(() => streams()[1].fail(true));
    await act(() => vi.advanceTimersByTimeAsync(3_900));
    expect(streams()).toHaveLength(2);
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(streams()).toHaveLength(3);

    // It is back: live, the notice goes, and the next failure waits 2 s again.
    act(() => streams()[2].emit("hello", {}));
    expect(screen.queryByText(/What you see may be old/)).toBeNull();
    act(() => streams()[2].fail(true));
    await act(() => vi.advanceTimersByTimeAsync(2_100));
    expect(streams()).toHaveLength(4);
  });

  test("a network drop is left to the browser, which retries by itself", async () => {
    routeFetch({
      "GET /api/sessions": () => json(200, []),
      "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    });
    renderWithProviders("/sessions");
    act(() => streams()[0].fail(false));
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(streams()).toHaveLength(1);
    expect(streams()[0].closed).toBe(false);
  });

  test("leaving the layout closes the stream and cancels the pending reopening", async () => {
    routeFetch({
      "GET /api/sessions": () => json(200, []),
      "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    });
    const { unmount } = renderWithProviders("/sessions");
    act(() => streams()[0].fail(true));
    unmount();
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(streams()).toHaveLength(1);
    expect(streams().every((stream) => stream.closed)).toBe(true);
  });
});

test("the first Tab stop is a skip link, and it moves focus to the page's main content", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []), "GET /api/machines": () => json(200, []) });
  renderWithProviders("/machines");
  await screen.findByRole("button", { name: "Add machine" });

  await userEvent.tab();
  const skip = screen.getByRole("link", { name: "Skip to main content" });
  expect(skip).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByRole("main")).toHaveFocus();
  // No route change: the address does not get a fragment.
  expect(window.location.hash).toBe("");
});

describe("the document title names the page", () => {
  test("by its section page, with the count of sessions that need you in front", async () => {
    routeFetch({
      "GET /api/sessions": () => json(200, [session({ alerting: true, status: "waiting" })]),
      "GET /api/machines": () => json(200, []),
    });
    const { router } = renderWithProviders("/machines");
    expect(document.title).toBe("Machines · Beacon");
    await vi.waitFor(() => expect(document.title).toBe("(1) Machines · Beacon"));
    await act(() => router.navigate("/nope"));
    expect(document.title).toBe("(1) Page not found · Beacon");
  });

  test("by the kind of page, on a page that draws its own h1", async () => {
    routeFetch({});
    renderRoutes(
      [{ path: "/sessions/:id", element: <p>x</p>, handle: { ownsHeading: true, title: "Session" } }],
      "/sessions/s1",
    );
    expect(document.title).toBe("Session · Beacon");
  });
});

describe("focus follows a change of page", () => {
  const routes = {
    "GET /api/sessions": () => json(200, []),
    "GET /api/machines": () => json(200, []),
    "GET /api/projects": () => json(200, []),
  };

  test("the first load leaves focus alone, going to another page moves it to the title", async () => {
    routeFetch(routes);
    const { router } = renderWithProviders("/sessions");
    const title = screen.getByRole("heading", { level: 1, name: "Sessions" });
    expect(title).not.toHaveFocus();

    await userEvent.click(screen.getByRole("link", { name: "Machines" }));
    expect(router.state.location.pathname).toBe("/machines");
    expect(screen.getByRole("heading", { level: 1, name: "Machines" })).toHaveFocus();
  });

  test("a tab inside the same page does not steal it", async () => {
    routeFetch({ ...routes, "GET /api/llm/status": () => json(200, { configured: false }) });
    const { router } = renderWithProviders("/audit");
    const box = document.createElement("input");
    document.body.append(box);
    box.focus();
    await act(() => router.navigate("/audit/llm"));
    expect(box).toHaveFocus();
    box.remove();
  });

  test("a detail page, which draws its own h1, takes it too", async () => {
    routeFetch(routes);
    const router = createMemoryRouter(
      [
        {
          element: <PanelLayout onLoggedOut={() => {}} />,
          children: [
            { path: "/sessions", element: <p>list</p> },
            { path: "/sessions/:id", element: <p>detail</p>, handle: { ownsHeading: true, title: "Session" } },
          ],
        },
      ],
      { initialEntries: ["/sessions"] },
    );
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    await act(() => router.navigate("/sessions/s1"));
    expect(screen.getByText("Session", { selector: "p.app-page-title" })).toHaveFocus();
  });
});

test("the live region for the reconnecting notice is on the page from the start", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  renderWithProviders("/sessions");
  const region = screen.getByRole("main").querySelector('[role="status"].app-live')!;
  expect(region).toBeEmptyDOMElement();

  act(() => FakeEventSource.latest().onerror?.());
  // The same element, now with the notice in it: what is written into an existing region is announced.
  expect(screen.getByRole("main").querySelector('[role="status"].app-live')).toBe(region);
  expect(region).toHaveTextContent(/What you see may be old/);
});

test("the page header reads: connection, what needs you, the page's own action, Log out", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, [session({ status: "waiting", alerting: true })]),
    "GET /api/machines": () => json(200, [machine()]),
  });
  renderWithProviders("/machines");

  const top = screen.getByRole("banner");
  const needYou = await within(top).findByRole("link", { name: "1 need you" });
  const add = await within(top).findByRole("button", { name: "Add machine" });
  const connection = within(top).getByText("Connecting");
  const logOut = within(top).getByRole("button", { name: "Log out" });
  const follows = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  expect(follows(connection, needYou)).toBe(true);
  expect(follows(needYou, add)).toBe(true);
  expect(follows(add, logOut)).toBe(true);
});
