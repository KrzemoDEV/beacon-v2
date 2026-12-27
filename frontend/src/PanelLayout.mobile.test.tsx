import { act, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import {
  FakeEventSource,
  health,
  json,
  machine,
  renderWithProviders,
  routeFetch,
  session,
} from "./test/fakes";
import { setViewport, stubViewport } from "./test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Object.defineProperty(window, "scrollY", { configurable: true, value: 0 });
});

function routes(overrides: Parameters<typeof routeFetch>[0] = {}) {
  return routeFetch({
    "GET /api/sessions": () =>
      json(200, [session({ session_id: "a", status: "waiting", alerting: true })]),
    "GET /api/tasks": () => json(200, []),
    "GET /api/machines": () => json(200, [machine()]),
    "GET /api/projects": () => json(200, []),
    "GET /api/tasks/counts": () =>
      json(200, {
        by_project: [],
        by_status: {
          queued: 1,
          assigned: 0,
          in_progress: 2,
          blocked: 0,
          review: 0,
          done: 9,
          failed: 0,
          cancelled: 0,
        },
      }),
    "GET /api/health": () => json(200, health()),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 2, default_partition_rows: 0 }),
    ...overrides,
  });
}

const tabBar = () => screen.getByRole("navigation", { name: "Main" });

test("a phone gets a tab bar with the pages used from a pocket, and no sidebar", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/sessions");

  const tabs = within(tabBar());
  // Badges are part of the link's name, as in the sidebar.
  expect(await tabs.findByRole("link", { name: "Sessions 1 need you" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(
    await tabs.findByRole("link", { name: "Review 2 proposals and ADRs waiting for you" }),
  ).toBeInTheDocument();
  expect(await tabs.findByRole("link", { name: "Tasks 3 open" })).toBeInTheDocument();
  expect(tabs.getByRole("link", { name: "Chat" })).toBeInTheDocument();
  expect(tabs.getByRole("button", { name: "More" })).toBeInTheDocument();
  // The pages that do not fit are behind More, not in the bar.
  expect(tabs.queryByRole("link", { name: "Machines" })).not.toBeInTheDocument();
  expect(screen.queryByText("Control room")).not.toBeInTheDocument();
  // One heading names the page: the phone header's h1, with the connection beside it.
  expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Sessions"]);
  expect(within(screen.getByRole("banner")).getByText("Connecting")).toBeInTheDocument();
});

test("a desktop window keeps the sidebar and has no tab bar", async () => {
  stubViewport(false);
  routes();
  renderWithProviders("/sessions");

  expect(await screen.findByText("Control room")).toBeInTheDocument();
  expect(within(tabBar()).queryByRole("button", { name: "More" })).not.toBeInTheDocument();
});

test("rotating the phone to a wide window swaps the navigation without a reload", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/sessions");
  await screen.findByRole("button", { name: "More" });

  act(() => setViewport(false));
  expect(await screen.findByText("Control room")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "More" })).not.toBeInTheDocument();
});

/** Scroll the window to `y` in a page 3000 px tall seen through an 800 px window. */
function scrollTo(y: number) {
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
  vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(3000);
  Object.defineProperty(window, "scrollY", { configurable: true, value: y });
  act(() => void window.dispatchEvent(new Event("scroll")));
}

test("the bar hides while the page scrolls down and returns on the first scroll up", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/sessions");
  const bar = tabBar();
  expect(bar).toHaveAttribute("data-state", "shown");

  // Near the top it stays; further down it slides away.
  scrollTo(60);
  expect(bar).toHaveAttribute("data-state", "shown");
  scrollTo(400);
  expect(bar).toHaveAttribute("data-state", "hidden");
  // Hidden, so a keyboard and a screen reader skip it.
  expect(bar).toHaveAttribute("inert");
  scrollTo(500);
  expect(bar).toHaveAttribute("data-state", "hidden");
  scrollTo(480);
  expect(bar).toHaveAttribute("data-state", "shown");
  expect(bar).not.toHaveAttribute("inert");
  // At the end of the page it is shown, whichever way the last scroll went.
  scrollTo(2200);
  expect(bar).toHaveAttribute("data-state", "shown");
});

test("a keyboard user can reach the hidden bar: Tab shows it again, not inert", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/sessions");
  const bar = tabBar();
  scrollTo(600);
  expect(bar).toHaveAttribute("data-state", "hidden");
  expect(bar).toHaveAttribute("inert");

  // The key press itself brings it back, before the browser moves the focus: an inert bar could
  // never receive that focus, so waiting for the focus would be waiting for nothing.
  fireEvent.keyDown(document.body, { key: "Tab" });
  expect(bar).toHaveAttribute("data-state", "shown");
  expect(bar).not.toHaveAttribute("inert");
  // Other keys do not.
  scrollTo(900);
  expect(bar).toHaveAttribute("data-state", "hidden");
  fireEvent.keyDown(document.body, { key: "ArrowDown" });
  expect(bar).toHaveAttribute("data-state", "hidden");
});

test("only a phone listens to the scroll: a desktop window never re-renders for it", async () => {
  const add = vi.spyOn(window, "addEventListener");
  const scrollListeners = () => add.mock.calls.filter(([type]) => type === "scroll").length;

  stubViewport(false);
  routes();
  const desktop = renderWithProviders("/sessions");
  await screen.findByText("Control room");
  expect(scrollListeners()).toBe(0);
  desktop.unmount();

  stubViewport(true);
  renderWithProviders("/sessions");
  await screen.findByRole("button", { name: "More" });
  expect(scrollListeners()).toBe(1);
});

test("rotating to a wide window closes the sheet, and rotating back does not reopen it", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/sessions");
  await userEvent.click(await screen.findByRole("button", { name: "More" }));
  expect(screen.getByRole("dialog", { name: "More" })).toBeInTheDocument();

  act(() => setViewport(false));
  expect(await screen.findByText("Control room")).toBeInTheDocument();
  act(() => setViewport(true));
  await screen.findByRole("button", { name: "More" });
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
});

test("going to another page shows the bar again", async () => {
  stubViewport(true);
  routes();
  const { router } = renderWithProviders("/sessions");
  scrollTo(600);
  expect(tabBar()).toHaveAttribute("data-state", "hidden");

  await act(() => router.navigate("/tasks"));
  expect(tabBar()).toHaveAttribute("data-state", "shown");
});

test("More opens a sheet with the other pages, a caption each, the status and Log out", async () => {
  stubViewport(true);
  routes({
    "GET /api/machines": () =>
      json(200, [
        machine({ machine_id: "a", name: "studio", last_seen_at: new Date().toISOString() }),
        machine({
          machine_id: "b",
          name: "laptop",
          last_seen_at: new Date(Date.now() - 19 * 3600 * 1000).toISOString(),
        }),
      ]),
    "GET /api/projects": () =>
      json(200, [
        { slug: "billing-api", name: "billing-api", archived_at: null },
        { slug: "field-app", name: "field-app", archived_at: null },
      ]),
  });
  renderWithProviders("/sessions");
  const more = await screen.findByRole("button", { name: "More" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(more);

  const sheet = screen.getByRole("dialog", { name: "More" });
  expect(sheet).toHaveAttribute("aria-modal", "true");
  expect(
    within(sheet)
      .getAllByRole("link")
      .map((link) => link.getAttribute("href")),
  ).toEqual(["/pulls", "/machines", "/projects", "/audit", "/settings"]);
  const row = (name: string) => within(sheet).getByRole("link", { name });
  // The caption describes the link; its name is the page.
  expect(row("Machines")).toHaveAccessibleDescription("2 machines · laptop offline 19 h");
  await vi.waitFor(() =>
    expect(row("Projects")).toHaveAccessibleDescription("billing-api, field-app"),
  );
  expect(row("Audit")).toHaveAccessibleDescription("Who did what in the panel, and when");
  expect(row("Settings")).toHaveAccessibleDescription("AI endpoint, action policies, panel login");
  expect(within(sheet).getByRole("region", { name: "System status" })).toBeInTheDocument();
  expect(within(sheet).getByRole("button", { name: "Log out" })).toBeInTheDocument();

  // While the sheet is open More is the lit tab.
  expect(more).toHaveAttribute("aria-expanded", "true");
  expect(more).toHaveAttribute("data-state", "active");
});

test("a link in the sheet goes to its page and closes it; More stays lit on that page", async () => {
  stubViewport(true);
  routes();
  const { router } = renderWithProviders("/sessions");
  await userEvent.click(await screen.findByRole("button", { name: "More" }));

  await userEvent.click(within(screen.getByRole("dialog", { name: "More" })).getByRole("link", { name: "Projects" }));
  expect(router.state.location.pathname).toBe("/projects");
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
  // On a page that lives behind More, More is the lit tab, and the sheet marks the page.
  const more = screen.getByRole("button", { name: "More" });
  expect(more).toHaveAttribute("data-state", "active");
  await userEvent.click(more);
  const sheet = screen.getByRole("dialog", { name: "More" });
  expect(within(sheet).getByRole("link", { name: "Projects" })).toHaveAttribute("aria-current", "page");
  expect(within(sheet).getByRole("link", { name: "Machines" })).not.toHaveAttribute("aria-current");
});

test("the browser's back button closes the sheet", async () => {
  stubViewport(true);
  routes();
  const { router } = renderWithProviders("/sessions");
  await userEvent.click(await screen.findByRole("button", { name: "More" }));
  await act(() => router.navigate("/tasks"));
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
});

test("More closes by Escape, by Close and by the scrim, and focus goes back to More", async () => {
  stubViewport(true);
  routes();
  const { baseElement } = renderWithProviders("/sessions");
  const more = await screen.findByRole("button", { name: "More" });

  await userEvent.click(more);
  expect(screen.getByRole("dialog", { name: "More" })).toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
  expect(more).toHaveFocus();

  await userEvent.click(more);
  await userEvent.click(within(screen.getByRole("dialog", { name: "More" })).getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
  expect(more).toHaveFocus();

  await userEvent.click(more);
  await userEvent.click(baseElement.querySelector(".ui-sheet-scrim")!);
  expect(screen.queryByRole("dialog", { name: "More" })).not.toBeInTheDocument();
});

test("Log out is in More", async () => {
  stubViewport(true);
  const fetchMock = routes({ "POST /api/auth/logout": () => json(204, null) });
  const onLoggedOut = vi.fn();
  renderWithProviders("/sessions", { onLoggedOut });
  await userEvent.click(await screen.findByRole("button", { name: "More" }));
  await userEvent.click(screen.getByRole("button", { name: "Log out" }));

  await vi.waitFor(() => expect(onLoggedOut).toHaveBeenCalled());
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/auth/logout",
    expect.objectContaining({ method: "POST" }),
  );
});

test("the phone's title for a missing page is the short one of the design", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/nope");
  expect(screen.getByRole("heading", { level: 1, name: "Not found" })).toBeInTheDocument();
  expect(document.title).toBe("Page not found · Beacon");
});

test("on a phone the missing page's way out is a full-width 44 px button", async () => {
  stubViewport(true);
  routes();
  renderWithProviders("/nope");

  const link = await screen.findByRole("link", { name: "Go to Sessions" });
  expect(link).toHaveAttribute("data-size", "lg");
  expect(link).toHaveAttribute("data-block", "true");
});
