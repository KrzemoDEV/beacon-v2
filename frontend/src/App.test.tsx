import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, vi } from "vitest";
import { App } from "./App";
import { FakeEventSource, health, json, routeFetch, session } from "./test/fakes";

beforeEach(() => {
  window.history.replaceState({}, "", "/"); // the browser router reads the real URL
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

/** A server that does not answer: what `fetch` does when the connection is refused. */
const refused = () => Promise.reject(new TypeError("Failed to fetch"));
const meCalls = (fetchMock: ReturnType<typeof routeFetch>) =>
  fetchMock.mock.calls.filter(([url]) => url === "/api/auth/me").length;

test("while it asks who is calling, the app says so instead of a bare Loading", async () => {
  routeFetch({ "GET /api/auth/me": () => new Promise<Response>(() => undefined) });
  render(<App />);
  expect(screen.getByRole("status")).toHaveTextContent("Checking your login");
  expect(screen.queryByText("Loading…")).toBeNull();
});

test("a failed Check again shows the unreachable screen, and the server's answer brings the setup back", async () => {
  let answer: () => Response | Promise<Response> = () => json(200, { configured: false, authenticated: false });
  routeFetch({ "GET /api/auth/me": () => answer() });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Check again" }));
  await screen.findByText(/Still locked/);

  // One failed try is the server being away, not the setup being wrong.
  answer = refused;
  await userEvent.click(screen.getByRole("button", { name: "Check again" }));
  expect(await screen.findByRole("heading", { name: "Can't reach Beacon" })).toBeInTheDocument();

  answer = () => json(200, { configured: false, authenticated: false });
  await userEvent.click(screen.getByRole("button", { name: "Retry now" }));
  expect(await screen.findByRole("heading", { name: "Finish the setup" })).toBeInTheDocument();
});

test("a deployment without login configured says what to set, with the command for each value", async () => {
  routeFetch({ "GET /api/auth/me": () => json(200, { configured: false, authenticated: false }) });
  render(<App />);

  expect(await screen.findByRole("heading", { level: 1, name: "Finish the setup" })).toBeInTheDocument();
  expect(screen.getByText("locked")).toBeInTheDocument();
  // Each value to copy is a labelled group with its own Copy button.
  const hash = screen.getByRole("group", { name: "1 · Password hash" });
  expect(within(hash).getByText("BEACON_PANEL_PASSWORD_HASH")).toBeInTheDocument();
  expect(within(hash).getByText("$ docker compose run --rm app beacon-hash-password")).toBeInTheDocument();
  expect(within(hash).getByRole("button", { name: /Copy/ })).toBeInTheDocument();
  const key = screen.getByRole("group", { name: "2 · Cookie signing key" });
  expect(within(key).getByText("BEACON_SECRET_KEY")).toBeInTheDocument();
  expect(within(key).getByText("$ openssl rand -hex 32")).toBeInTheDocument();
  const restart = screen.getByRole("group", { name: "3 · Restart" });
  expect(within(restart).getByText("docker compose up -d")).toBeInTheDocument();
});

test("Check again asks the server once more without a reload, and moves on when login is set up", async () => {
  let configured = false;
  const fetchMock = routeFetch({
    "GET /api/auth/me": () => json(200, { configured, authenticated: false }),
  });
  render(<App />);
  const button = await screen.findByRole("button", { name: "Check again" });
  expect(meCalls(fetchMock)).toBe(1);

  // Still not configured: it says so, in words, and the screen stays.
  await userEvent.click(button);
  expect(await screen.findByText(/Still locked/)).toBeInTheDocument();
  expect(meCalls(fetchMock)).toBe(2);

  configured = true;
  await userEvent.click(screen.getByRole("button", { name: "Check again" }));
  expect(await screen.findByLabelText("Password")).toBeInTheDocument();
  expect(meCalls(fetchMock)).toBe(3);
});

test("a wrong password says so", async () => {
  routeFetch({
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: false }),
    "POST /api/auth/login": () => json(401, { detail: "wrong password" }),
  });
  render(<App />);
  await userEvent.type(await screen.findByLabelText("Password"), "nope");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Wrong password.");
  expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
});

test("logging in opens the board", async () => {
  let loggedIn = false;
  routeFetch({
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: loggedIn }),
    "POST /api/auth/login": () => {
      loggedIn = true;
      return json(204, null);
    },
    "GET /api/sessions": () => json(200, [session({ machine: "studio" })]),
  });
  render(<App />);
  await userEvent.type(await screen.findByLabelText("Password"), "right");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  // The panel is up: its top bar shows the stream connecting.
  await within(await screen.findByRole("banner")).findByText("Connecting");
  act(() => FakeEventSource.latest().emit("hello", {}));
  expect(await screen.findByText("studio")).toBeInTheDocument();
});

test("an unreachable backend says what still works and what the panel saw, copyable", async () => {
  routeFetch({ "GET /api/auth/me": refused });
  render(<App />);

  expect(await screen.findByRole("heading", { level: 1, name: "Can't reach Beacon" })).toBeInTheDocument();
  expect(screen.getByText("unreachable")).toBeInTheDocument();
  expect(screen.getByText(/Your sessions keep working on their machines/)).toBeInTheDocument();
  const saw = screen.getByRole("group", { name: "What the panel saw" });
  expect(within(saw).getByText("GET /api/auth/me · TypeError: Failed to fetch")).toBeInTheDocument();
  expect(within(saw).getByRole("button", { name: /Copy/ })).toBeInTheDocument();
});

test("an error answer is shown as the request and its status", async () => {
  routeFetch({ "GET /api/auth/me": () => json(502, "Bad Gateway") });
  render(<App />);
  expect(await screen.findByText("GET /api/auth/me · 502")).toBeInTheDocument();
});

test("Retry now asks again at once, and the panel opens when the server is back", async () => {
  let up = false;
  const fetchMock = routeFetch({
    "GET /api/auth/me": () => (up ? json(200, { configured: true, authenticated: false }) : refused()),
  });
  render(<App />);
  await screen.findByRole("button", { name: "Retry now" });
  expect(meCalls(fetchMock)).toBe(1);

  // Still down: the count of tries goes up and the screen stays.
  await userEvent.click(screen.getByRole("button", { name: "Retry now" }));
  await vi.waitFor(() => expect(meCalls(fetchMock)).toBe(2));
  expect(await screen.findByText("2", { selector: "b" })).toBeInTheDocument(); // attempt 2

  up = true;
  await userEvent.click(screen.getByRole("button", { name: "Retry now" }));
  expect(await screen.findByLabelText("Password")).toBeInTheDocument();
});

describe("the unreachable screen retries by itself", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  test("after 2 s, then 4 s, and says how long is left and how long ago the last try was", async () => {
    const fetchMock = routeFetch({ "GET /api/auth/me": refused });
    render(<App />);
    await screen.findByRole("button", { name: "Retry now" });
    expect(meCalls(fetchMock)).toBe(1);
    expect(screen.getByText(/Trying again by itself in/)).toHaveTextContent("in 2 s · attempt 1 · last try 0 s ago");

    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(meCalls(fetchMock)).toBe(1);
    expect(screen.getByText(/Trying again by itself in/)).toHaveTextContent("in 1 s · attempt 1 · last try 1 s ago");

    await act(() => vi.advanceTimersByTimeAsync(1_100));
    await vi.waitFor(() => expect(meCalls(fetchMock)).toBe(2));
    // The second failure waits twice as long.
    await waitFor(() => expect(screen.getByText(/Trying again by itself in/)).toHaveTextContent("attempt 2"));
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(meCalls(fetchMock)).toBe(2);
    await act(() => vi.advanceTimersByTimeAsync(1_200));
    await vi.waitFor(() => expect(meCalls(fetchMock)).toBe(3));
  });

  test("the panel opens by itself once the server answers", async () => {
    let up = false;
    routeFetch({
      "GET /api/auth/me": () => (up ? json(200, { configured: true, authenticated: false }) : refused()),
    });
    render(<App />);
    await screen.findByRole("button", { name: "Retry now" });
    up = true;
    await act(() => vi.advanceTimersByTimeAsync(2_100));
    expect(await screen.findByLabelText("Password")).toBeInTheDocument();
  });
});

test("the machines page keeps the board's stream open", async () => {
  routeFetch({
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    "GET /api/sessions": () => json(200, []),
    "GET /api/machines": () => json(200, []),
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("link", { name: "Machines" }));
  expect(await screen.findByRole("button", { name: "Add machine" })).toBeInTheDocument();
  expect(window.location.pathname).toBe("/machines");
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(FakeEventSource.latest().closed).toBe(false);
});

test("a deep link opens that page", async () => {
  window.history.replaceState({}, "", "/machines");
  routeFetch({
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    "GET /api/sessions": () => json(200, []),
    "GET /api/machines": () => json(200, []),
  });
  render(<App />);
  expect(await screen.findByRole("button", { name: "Add machine" })).toBeInTheDocument();
});

test("a 401 from a query shows the login screen", async () => {
  routeFetch({
    "GET /api/auth/me": () => json(200, { configured: true, authenticated: true }),
    "GET /api/sessions": () => json(401, { detail: "not logged in" }),
  });
  render(<App />);
  expect(await screen.findByLabelText("Password")).toBeInTheDocument();
});

describe("the version under a gate card", () => {
  // /api/health is public: the version is known before anyone logs in.
  test("shows under the login and the not-configured cards", async () => {
    routeFetch({
      "GET /api/auth/me": () => json(200, { configured: true, authenticated: false }),
      "GET /api/health": () => json(200, health({ version: "2.1.0" })),
    });
    const { unmount } = render(<App />);
    expect(await screen.findByText("Beacon 2.1.0")).toBeInTheDocument();
    unmount();

    routeFetch({
      "GET /api/auth/me": () => json(200, { configured: false, authenticated: false }),
      "GET /api/health": () => json(200, health({ version: "2.1.0" })),
    });
    render(<App />);
    expect(await screen.findByText("Beacon 2.1.0")).toBeInTheDocument();
  });

  test("a health check that fails leaves the card as it is", async () => {
    routeFetch({
      "GET /api/auth/me": () => json(200, { configured: true, authenticated: false }),
      "GET /api/health": () => json(503, { status: "degraded" }),
    });
    render(<App />);
    await screen.findByLabelText("Password");
    expect(screen.queryByText(/^Beacon \d/)).toBeNull();
  });

  test("the unreachable screen shows the last version that was read, and none if none was", async () => {
    // The health answer came, then the server went away.
    routeFetch({
      "GET /api/auth/me": () => json(502, "Bad Gateway"),
      "GET /api/health": () => json(200, health({ version: "2.1.0" })),
    });
    const { unmount } = render(<App />);
    await screen.findByRole("heading", { name: "Can't reach Beacon" });
    expect(await screen.findByText("Beacon 2.1.0")).toBeInTheDocument();
    unmount();

    routeFetch({ "GET /api/auth/me": () => json(502, "Bad Gateway"), "GET /api/health": refused });
    render(<App />);
    await screen.findByRole("heading", { name: "Can't reach Beacon" });
    expect(screen.queryByText(/^Beacon \d/)).toBeNull();
  });
});
