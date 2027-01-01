import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi, type Mock } from "vitest";
import type { MachineSummary } from "../api/client";
import { stubViewport } from "../test/viewport";
import { agentAction, FakeEventSource, json, machine, renderWithProviders, routeFetch } from "../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const minutesAgo = (n: number) => new Date(Date.now() - n * 60_000).toISOString();

const connected: MachineSummary["agent"] = {
  enabled: true,
  available: true,
  state: "connected",
  agent_version: "0.4.2",
  connected_at: minutesAgo(360),
  managed_sessions: 2,
};

/** A machine that reported a minute ago. */
function reporting(name: string, overrides: Partial<MachineSummary> = {}): MachineSummary {
  return machine({ machine_id: name, name, hostname: `${name}.example`, last_seen_at: minutesAgo(1), ...overrides });
}

const enrollment = {
  enrollment_id: "e1",
  base_url: "https://beacon.example",
  token: "enr_x",
  expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
  command: "curl -fsSL https://beacon.example/install.sh | sh -s -- enr_x",
};

const created = (command = enrollment.command) => json(201, { ...enrollment, command });

describe("the list", () => {
  test("each machine says its state in a word, and revoked ones sit apart under Revoked", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [
          reporting("fresh"),
          reporting("quiet", { last_seen_at: minutesAgo(120) }),
          machine({ machine_id: "new", name: "new", last_seen_at: null }),
          machine({ machine_id: "gone", name: "gone", revoked_at: minutesAgo(5) }),
        ]),
    });
    renderWithProviders("/machines");

    const card = async (name: string) => within(await screen.findByRole("article", { name }));
    expect((await card("fresh")).getByText("reporting")).toBeInTheDocument();
    expect((await card("quiet")).getByText("stale · 2 h")).toBeInTheDocument();
    expect((await card("new")).getByText("no report yet")).toBeInTheDocument();

    expect(screen.queryByRole("article", { name: "gone" })).toBeNull();
    const revoked = screen.getByRole("region", { name: /Revoked/ });
    expect(within(revoked).getByText("gone")).toBeInTheDocument();
    expect(within(revoked).getByText("revoked")).toBeInTheDocument();
  });

  test("a card names the agent, the platform and the tools the machine's sessions used", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [
          reporting("studio", {
            os: "macOS 15.2",
            arch: "arm64",
            tools: ["claude-code", "omp"],
            agent: connected,
            sessions: { by_status: { idle: 0, working: 1, ready: 0, waiting: 0, error: 0, done: 4 }, live: 1, stale: 1 },
          }),
        ]),
    });
    renderWithProviders("/machines");
    const card = within(await screen.findByRole("article", { name: "studio" }));
    expect(card.getByText("studio.example")).toBeInTheDocument();
    expect(card.getByText("macOS 15.2 arm64")).toBeInTheDocument();
    expect(card.getByText("Agent connected")).toBeInTheDocument();
    expect(card.getByText("v0.4.2 · up 6 h · 2 managed sessions")).toBeInTheDocument();
    expect(card.getByText("claude-code")).toBeInTheDocument();
    expect(card.getByText("omp")).toBeInTheDocument();
    expect(card.getByText("1 stale session")).toBeInTheDocument();
    expect(card.getByText(/Sessions · 5/)).toBeInTheDocument();
  });

  test("Sessions · N opens the board filtered to that machine, whatever its name holds", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [
          reporting("studio", { sessions: { by_status: { working: 2, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 }, live: 2, stale: 0 } }),
          reporting("a&b=c", { sessions: { by_status: { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 }, live: 0, stale: 0 } }),
        ]),
    });
    renderWithProviders("/machines");

    const card = within(await screen.findByRole("article", { name: "studio" }));
    expect(card.getByRole("link", { name: /Sessions · 2/ })).toHaveAttribute("href", "/sessions?machine=studio");
    // A machine with no session has nothing to open.
    expect(within(screen.getByRole("article", { name: "a&b=c" })).queryByRole("link", { name: /Sessions/ })).not.toBeInTheDocument();
  });

  test("the session count says it includes sessions outside a project, which the board it opens does not list", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [
          reporting("studio", { sessions: { by_status: { working: 2, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 }, live: 2, stale: 0 } }),
          reporting("quiet", { sessions: { by_status: { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 }, live: 0, stale: 0 } }),
        ]),
    });
    renderWithProviders("/machines");

    const studio = within(await screen.findByRole("article", { name: "studio" }));
    expect(studio.getByRole("link", { name: "Sessions · 2 incl. unlinked" })).toBeInTheDocument();
    // Nothing to qualify when there is no session.
    expect(within(screen.getByRole("article", { name: "quiet" })).getByText(/Sessions · 0/)).not.toHaveTextContent("incl. unlinked");
  });

  test("hostname and platform are separate bidi-isolated elements, so one cannot reorder the other", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [reporting("studio", { hostname: "\u202Ehost", os: "macOS 15.2", arch: "arm64" })]),
    });
    renderWithProviders("/machines");
    const card = within(await screen.findByRole("article", { name: "studio" }));
    expect(card.getByText("\u202Ehost").tagName).toBe("BDI");
    expect(card.getByText("macOS 15.2 arm64").tagName).toBe("BDI");
  });

  test("a machine that never reported is not called stale in the Reporting tile", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [reporting("a"), machine({ machine_id: "n", name: "newbox", last_seen_at: null })]),
    });
    renderWithProviders("/machines");
    const tile = within(await screen.findByRole("group", { name: "Reporting" }));
    expect(tile.getByText(/no report yet · newbox/)).toBeInTheDocument();
    expect(tile.queryByText(/stale/)).toBeNull();
  });

  test("the headline numbers count reporting machines, agents and tools", async () => {
    routeFetch({
      "GET /api/machines": () =>
        json(200, [
          reporting("a", { tools: ["claude-code", "codex"], agent: connected }),
          reporting("b", { tools: ["claude-code"] }),
          reporting("c", { last_seen_at: minutesAgo(600) }),
        ]),
    });
    renderWithProviders("/machines");
    const tile = async (name: string) => within(await screen.findByRole("group", { name }));
    expect((await tile("Reporting")).getByText("2")).toBeInTheDocument();
    expect((await tile("Reporting")).getByText("stale · c")).toBeInTheDocument();
    expect((await tile("Agents connected")).getByText("1")).toBeInTheDocument();
    expect((await tile("Tools")).getByText("claude-code 2 · codex 1")).toBeInTheDocument();
  });

  test("it says it is loading in the shape of the content, not with a bare word", () => {
    routeFetch({ "GET /api/machines": () => new Promise<Response>(() => undefined) });
    renderWithProviders("/machines");
    expect(screen.getByText("Loading enrolled machines").closest("[aria-busy]")).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByText(/No machines enrolled/)).toBeNull();
  });

  test("a failed load shows the error in place of the list, with a retry, and no empty sentence", async () => {
    routeFetch({ "GET /api/machines": () => json(500, { detail: "database is down" }) });
    renderWithProviders("/machines");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load machines");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText(/No machines enrolled/)).toBeNull();
  });

  test("with no machines the page says what to do and offers the one Add machine button", async () => {
    routeFetch({ "GET /api/machines": () => json(200, []) });
    renderWithProviders("/machines");
    expect(await screen.findByText("No machines enrolled yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Add machine" })).toHaveLength(1);
  });
});

describe("the agent switch", () => {
  test("turning it off asks the server, and shows the change at once", async () => {
    let enabled = true;
    const fetchMock = routeFetch({
      "GET /api/machines": () => json(200, [reporting("studio", { agent: { ...connected, enabled } })]),
      "PATCH /api/machines/studio/agent": (init) => {
        enabled = JSON.parse(init!.body as string).enabled;
        return json(200, reporting("studio", { agent: { ...connected, enabled } }));
      },
    });
    renderWithProviders("/machines");
    const toggle = await screen.findByRole("switch", { name: "Beacon may start sessions on studio" });
    expect(toggle).toBeChecked();

    await userEvent.click(toggle);
    const call = fetchMock.mock.calls.find(([url]) => url === "/api/machines/studio/agent")!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ enabled: false });
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(await screen.findByText(/Beacon starts no sessions here/)).toBeInTheDocument();
  });

  test("a refusal is shown on the card and the switch goes back", async () => {
    routeFetch({
      "GET /api/machines": () => json(200, [reporting("studio", { agent: connected })]),
      "PATCH /api/machines/studio/agent": () => json(409, { detail: "agents are turned off" }),
    });
    renderWithProviders("/machines");
    const toggle = await screen.findByRole("switch", { name: /Beacon may start sessions/ });
    await userEvent.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent("agents are turned off");
    expect(toggle).toBeChecked();
  });

  test("allowing a never-connected agent asks first, and the card turns connected from the stream", async () => {
    let agent: MachineSummary["agent"] = { enabled: false, available: true, state: "not_installed" };
    const fetchMock = routeFetch({
      "GET /api/machines": () => json(200, [reporting("mini", { agent })]),
      "PATCH /api/machines/mini/agent": () => {
        agent = { ...agent, enabled: true };
        return json(200, reporting("mini", { agent }));
      },
    });
    const patches = () => fetchMock.mock.calls.filter(([url]) => url === "/api/machines/mini/agent");
    renderWithProviders("/machines");
    const toggle = await screen.findByRole("switch", { name: "Allow an agent on mini" });

    await userEvent.click(toggle);
    const dialog = screen.getByRole("dialog", { name: "Allow an agent on mini?" });
    expect(dialog).toHaveTextContent("allowed_roots");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(patches()).toHaveLength(0);
    expect(toggle).not.toBeChecked();

    await userEvent.click(toggle);
    await userEvent.click(screen.getByRole("button", { name: "Allow the agent" }));
    expect(await screen.findByText("Waiting for the agent")).toBeInTheDocument();
    expect(JSON.parse(patches()[0][1]!.body as string)).toEqual({ enabled: true });
    expect(toggle).toBeChecked();

    agent = { ...connected };
    act(() => FakeEventSource.latest().emit("agent", { type: "agent", machine_id: "mini", change: "connected" }));
    expect(await screen.findByText("Agent connected")).toBeInTheDocument();
  });

  test("a refused agent shows on the card, with its switch", async () => {
    const agent: MachineSummary["agent"] = {
      enabled: false,
      available: true,
      state: "not_installed",
      refused_at: minutesAgo(5),
    };
    routeFetch({ "GET /api/machines": () => json(200, [reporting("mini", { agent })]) });
    renderWithProviders("/machines");
    const card = within(await screen.findByRole("article", { name: "mini" }));
    expect(card.getByText("An agent tried to connect, allow it")).toBeInTheDocument();
    expect(card.getByRole("switch", { name: "Allow an agent on mini" })).not.toBeChecked();
  });

  test("with agents off there is no switch", async () => {
    const agent: MachineSummary["agent"] = { enabled: false, available: false, state: "not_installed" };
    routeFetch({ "GET /api/machines": () => json(200, [reporting("mini", { agent })]) });
    renderWithProviders("/machines");
    const card = within(await screen.findByRole("article", { name: "mini" }));
    expect(card.getByText("Agents are off")).toBeInTheDocument();
    expect(card.queryByRole("switch")).toBeNull();
  });

  test("a revoked machine has no switch", async () => {
    routeFetch({ "GET /api/machines": () => json(200, [reporting("gone", { revoked_at: minutesAgo(5) })]) });
    renderWithProviders("/machines");
    await screen.findByRole("region", { name: /Revoked/ });
    expect(screen.queryByRole("switch")).toBeNull();
  });
});

describe("the agent's actions", () => {
  const ACTIONS = "/api/machines/studio/agent/actions";
  const openList = async () => {
    await userEvent.click(await screen.findByRole("button", { name: "Recent agent actions on studio" }));
    return within(screen.getByRole("dialog", { name: "Agent actions on studio" }));
  };
  const machines = () => json(200, [reporting("studio", { agent: connected })]);

  test("are asked for only when the list is opened, and each says what, where, who, how it ended and when", async () => {
    const fetchMock = routeFetch({
      "GET /api/machines": machines,
      [`GET ${ACTIONS}`]: () =>
        json(200, [
          agentAction({
            kind: "send_input",
            session_id: "5e55-1",
            actor_kind: "orchestrator",
            actor_id: "chat-7",
            created_at: minutesAgo(3),
          }),
        ]),
    });
    renderWithProviders("/machines");
    await screen.findByRole("article", { name: "studio" });
    const asked = () => fetchMock.mock.calls.filter(([url]) => url === ACTIONS);
    expect(asked()).toHaveLength(0);

    const list = await openList();
    const row = within(await list.findByRole("listitem"));
    expect(asked()).toHaveLength(1);
    expect(row.getByText("Send input")).toBeInTheDocument();
    expect(row.getByRole("link", { name: "5e55-1" })).toHaveAttribute("href", "/sessions/5e55-1");
    expect(row.getByText("ai")).toBeInTheDocument();
    expect(row.getByText("chat-7")).toBeInTheDocument();
    expect(row.getByText("succeeded")).toBeInTheDocument();
    expect(row.getByText("3 min ago").tagName).toBe("TIME");
    // It only shows: nothing in the list sends, repeats or stops an action.
    expect(list.queryByRole("button")).toBeNull();
  });

  test("an empty list says so", async () => {
    routeFetch({ "GET /api/machines": machines, [`GET ${ACTIONS}`]: () => json(200, []) });
    renderWithProviders("/machines");
    const list = await openList();
    expect(await list.findByText("No agent actions yet")).toBeInTheDocument();
    expect(list.queryByRole("list")).toBeNull();
  });

  test("a failed action shows its status and why, and does not link a session that never started", async () => {
    routeFetch({
      "GET /api/machines": machines,
      [`GET ${ACTIONS}`]: () =>
        json(200, [
          agentAction({
            state: "failed",
            session_id: "never-ran",
            error_code: "cwd_not_allowed",
            error_message: "<b>/srv</b> is outside allowed_roots",
          }),
        ]),
    });
    renderWithProviders("/machines");
    const list = await openList();
    const row = within(await list.findByRole("listitem"));
    expect(row.getByText("failed")).toBeInTheDocument();
    expect(row.getByText("<b>/srv</b> is outside allowed_roots (cwd_not_allowed)")).toBeInTheDocument();
    expect(row.queryByText("succeeded")).toBeNull();
    expect(row.getByText("never-ran")).toBeInTheDocument();
    expect(row.queryByRole("link")).toBeNull();
  });

  test("a new action on the stream shows up in the open list", async () => {
    let actions = [agentAction({ action_id: "a1", kind: "start_session" })];
    routeFetch({ "GET /api/machines": machines, [`GET ${ACTIONS}`]: () => json(200, actions) });
    renderWithProviders("/machines");
    const list = await openList();
    expect(await list.findAllByRole("listitem")).toHaveLength(1);

    actions = [agentAction({ action_id: "a2", kind: "stop_session", state: "queued" }), ...actions];
    // The frame as dispatch.py's `_announce` sends it.
    act(() =>
      FakeEventSource.latest().emit("agent", {
        type: "agent",
        machine_id: "studio",
        change: "action",
        action_id: "a2",
        kind: "stop_session",
        state: "queued",
      }),
    );
    expect(await list.findByText("Stop session")).toBeInTheDocument();
    const rows = list.getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("queued");
  });

  test("while they load it says so, and a failed load can be retried with the card still there", async () => {
    let answer: (response: Response) => void = () => undefined;
    let first = true;
    routeFetch({
      "GET /api/machines": machines,
      [`GET ${ACTIONS}`]: () => {
        if (!first) return json(200, [agentAction()]);
        first = false;
        return new Promise<Response>((resolve) => (answer = resolve));
      },
    });
    renderWithProviders("/machines");
    const list = await openList();
    expect(list.getByText("Loading agent actions").closest("[aria-busy]")).toHaveAttribute("aria-busy", "true");

    await act(async () => answer(json(500, { detail: "database is down" })));
    expect(await list.findByRole("alert")).toHaveTextContent("Could not load agent actions");
    expect(list.queryByText("No agent actions yet")).toBeNull();
    expect(screen.getByRole("switch", { name: "Beacon may start sessions on studio" })).toBeInTheDocument();

    await userEvent.click(list.getByRole("button", { name: "Retry" }));
    expect(await list.findByText("Start session")).toBeInTheDocument();
    expect(list.queryByRole("alert")).toBeNull();
  });

  test("on a phone the list is a sheet", async () => {
    stubViewport(true);
    routeFetch({ "GET /api/machines": machines, [`GET ${ACTIONS}`]: () => json(200, [agentAction()]) });
    renderWithProviders("/machines");
    const list = await openList();
    expect(await list.findByText("Start session")).toBeInTheDocument();
    expect(list.getByRole("button", { name: "Close" })).toBeInTheDocument();
  });
});

describe("revoking", () => {
  function revokeRoutes() {
    let revoked = false;
    const fetchMock = routeFetch({
      "GET /api/machines": () =>
        json(200, [reporting("laptop", revoked ? { revoked_at: minutesAgo(0) } : {})]),
      "POST /api/machines/laptop/revoke": () => {
        revoked = true;
        return json(200, reporting("laptop", { revoked_at: minutesAgo(0) }));
      },
    });
    return fetchMock;
  }

  test("asks first, says what stops, and revokes only on the destructive button", async () => {
    const fetchMock = revokeRoutes();
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "Revoke laptop…" }));

    const dialog = await screen.findByRole("dialog", { name: "Revoke laptop?" });
    expect(dialog).toHaveTextContent(/stops accepting laptop.s token at once/);
    expect(fetchMock).not.toHaveBeenCalledWith("/api/machines/laptop/revoke", expect.anything());

    await userEvent.click(within(dialog).getByRole("button", { name: "Revoke laptop" }));
    expect(await screen.findByRole("region", { name: /Revoked/ })).toHaveTextContent("laptop");
    expect(screen.queryByRole("article", { name: "laptop" })).toBeNull();
  });

  test("after revoking, the focus goes to the Revoked section, where the machine went", async () => {
    revokeRoutes();
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "Revoke laptop…" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Revoke laptop" }));
    const revoked = await screen.findByRole("region", { name: /Revoked/ });
    await waitFor(() => expect(revoked).toHaveFocus());
  });

  test("a refusal is shown in the confirmation, and is gone when it is opened again", async () => {
    routeFetch({
      "GET /api/machines": () => json(200, [reporting("laptop")]),
      "POST /api/machines/laptop/revoke": () => json(500, { detail: "could not revoke" }),
    });
    renderWithProviders("/machines");
    const open = await screen.findByRole("button", { name: "Revoke laptop…" });
    await userEvent.click(open);
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Revoke laptop" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("could not revoke");

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await userEvent.click(open);
    expect(within(await screen.findByRole("dialog")).queryByRole("alert")).toBeNull();
  });

  test("Cancel leaves the machine as it was and returns the focus to Revoke", async () => {
    const fetchMock = revokeRoutes();
    renderWithProviders("/machines");
    const open = await screen.findByRole("button", { name: "Revoke laptop…" });
    await userEvent.click(open);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(open).toHaveFocus();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/machines/laptop/revoke", expect.anything());
  });

  test("on a phone the confirmation is a sheet with the same words", async () => {
    stubViewport(true);
    revokeRoutes();
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "Revoke laptop…" }));
    const sheet = await screen.findByRole("dialog", { name: "Revoke laptop?" });
    expect(within(sheet).getByRole("button", { name: "Revoke laptop" })).toBeInTheDocument();
  });
});

describe("at most three machines in view", () => {
  const five = () => ["a", "b", "c", "d", "e"].map((name) => reporting(name));
  const STEP = 312;
  let scrollTo: Mock;

  // jsdom does no layout: give the cards a position (312 px apart) and the row a scrollTo.
  beforeEach(() => {
    scrollTo = vi.fn();
    Element.prototype.scrollTo = scrollTo;
    Object.defineProperty(HTMLElement.prototype, "offsetLeft", {
      configurable: true,
      get(this: HTMLElement) {
        return this.parentElement ? [...this.parentElement.children].indexOf(this) * STEP : 0;
      },
    });
  });
  afterEach(() => {
    // @ts-expect-error: removes the stub; jsdom has no Element.scrollTo of its own.
    delete Element.prototype.scrollTo;
    // @ts-expect-error: back to jsdom's own (a plain 0).
    delete HTMLElement.prototype.offsetLeft;
  });

  test("with more than three it counts 1–3 of N, and Previous is unavailable at the start", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    expect(await screen.findByText("1–3 of 5")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous machines" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "Next machines" })).not.toHaveAttribute("aria-disabled", "true");
  });

  test("an unavailable end button does nothing when pressed", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "Previous machines" }));
    expect(scrollTo).not.toHaveBeenCalled();
  });

  test("Next scrolls a page of three but stops so the last page is full", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "Next machines" }));
    expect(scrollTo).toHaveBeenCalledWith({ left: 2 * STEP });
  });

  test("when the row has scrolled to the end the counter follows and Next is disabled", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    const row = await screen.findByRole("list", { name: "Enrolled machines" });
    Object.defineProperty(row, "scrollLeft", { configurable: true, value: 2 * STEP });
    fireEvent.scroll(row);
    expect(await screen.findByText("3–5 of 5")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next machines" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "Previous machines" })).not.toHaveAttribute("aria-disabled", "true");
  });

  test("pressing Next to the end leaves the focus on the button, not on the page", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    const next = await screen.findByRole("button", { name: "Next machines" });
    await userEvent.click(next);
    const row = screen.getByRole("list", { name: "Enrolled machines" });
    Object.defineProperty(row, "scrollLeft", { configurable: true, value: 2 * STEP });
    fireEvent.scroll(row);
    await screen.findByText("3–5 of 5");
    expect(next).toHaveFocus();
  });

  test("the caption promises sideways scrolling only while the row really scrolls", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five()) });
    renderWithProviders("/machines");
    const row = await screen.findByRole("list", { name: "Enrolled machines" });
    expect(screen.queryByText(/scroll sideways/)).toBeNull();

    // The container is wide: the row holds more than it shows, and the window is resized.
    Object.defineProperty(row, "scrollWidth", { configurable: true, value: 1600 });
    Object.defineProperty(row, "clientWidth", { configurable: true, value: 1000 });
    fireEvent(window, new Event("resize"));
    expect(await screen.findByText(/three at a time, scroll sideways for more/)).toBeInTheDocument();
  });

  test("three machines or fewer have no counter and no arrows", async () => {
    routeFetch({ "GET /api/machines": () => json(200, five().slice(0, 3)) });
    renderWithProviders("/machines");
    await screen.findByRole("article", { name: "c" });
    expect(screen.queryByText(/of 3/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Next machines" })).toBeNull();
  });
});

describe("Add machine", () => {
  const baseRoutes = { "GET /api/machines": () => json(200, []) };
  const open = async () => {
    // With no machines the button moves from the page header into the empty state: wait for that.
    await screen.findByText("No machines enrolled yet");
    await userEvent.click(screen.getByRole("button", { name: "Add machine" }));
    return screen.findByRole("dialog", { name: "Add machine" });
  };
  const bodyOf = (fetchMock: Mock<(input: string, init?: RequestInit) => Promise<Response>>, nth: number) => {
    const posts = fetchMock.mock.calls.filter(([url, init]) => url === "/api/enrollments" && init?.method === "POST");
    return JSON.parse(posts[nth][1]!.body as string);
  };

  test("opens with a one-time command for the default address", async () => {
    const fetchMock = routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": () => created(),
      "GET /api/enrollments/e1": () => json(200, { expires_at: enrollment.expires_at, used_at: null, machine: null }),
    });
    renderWithProviders("/machines");
    const dialog = await open();

    expect(await within(dialog).findByText(enrollment.command)).toBeInTheDocument();
    expect(bodyOf(fetchMock, 0)).toEqual({});
    expect(within(dialog).getByLabelText(/Address the machine reaches Beacon at/)).toHaveValue(
      "https://beacon.example",
    );
    expect(within(dialog).getByRole("button", { name: "Copy command" })).toBeInTheDocument();
  });

  test("changing the address makes a new command for that address, not one per keystroke", async () => {
    const fetchMock = routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": (init) => {
        const { base_url } = JSON.parse(init!.body as string);
        return created(base_url ? `sh ${base_url}` : enrollment.command);
      },
      "GET /api/enrollments/e1": () => json(200, { expires_at: enrollment.expires_at, used_at: null, machine: null }),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    await within(dialog).findByText(enrollment.command);

    const field = within(dialog).getByLabelText(/Address the machine reaches Beacon at/);
    await userEvent.clear(field);
    await userEvent.type(field, "  http://192.0.2.10:8000 ");
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/enrollments")).toHaveLength(1);

    await userEvent.tab();
    expect(await within(dialog).findByText("sh http://192.0.2.10:8000")).toBeInTheDocument();
    expect(bodyOf(fetchMock, 1)).toEqual({ base_url: "http://192.0.2.10:8000" });
  });

  test("an address the server refuses is said under the field, and no command is shown", async () => {
    routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": (init) =>
        JSON.parse(init!.body as string).base_url
          ? json(422, { detail: "not a usable address" })
          : created(),
      "GET /api/enrollments/e1": () => json(200, { expires_at: enrollment.expires_at, used_at: null, machine: null }),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    await within(dialog).findByText(enrollment.command);
    const field = within(dialog).getByLabelText(/Address the machine reaches Beacon at/);
    await userEvent.clear(field);
    await userEvent.type(field, "nope");
    await userEvent.tab();

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("not a usable address");
    expect(within(dialog).queryByText(enrollment.command)).toBeNull();
    expect(field).toBeInvalid();
  });

  test("if the first command cannot be made, the window says so and can try again", async () => {
    let fail = true;
    routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": () => (fail ? json(500, { detail: "boom" }) : created()),
      "GET /api/enrollments/e1": () => json(200, { expires_at: enrollment.expires_at, used_at: null, machine: null }),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Could not make an install command");

    fail = false;
    await userEvent.click(within(dialog).getByRole("button", { name: "Retry" }));
    expect(await within(dialog).findByText(enrollment.command)).toBeInTheDocument();
  });

  test("step 2 waits for the first report, and says so when the machine ran the command", async () => {
    let status: object = { expires_at: enrollment.expires_at, used_at: null, machine: null };
    routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": () => created(),
      "GET /api/enrollments/e1": () => json(200, status),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    expect(await within(dialog).findByText("waiting for the first report")).toBeInTheDocument();
    expect(within(dialog).getByText(/expires in 1[45]:\d\d/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Step 1 of 2/)).toBeInTheDocument();
    status = {
      expires_at: enrollment.expires_at,
      used_at: minutesAgo(0),
      machine: machine({ machine_id: "new", name: "newbox", last_seen_at: null }),
    };
    // The window polls: the next answer moves it to step 2 without a click.
    expect(await within(dialog).findByText(/Step 2 of 2 · newbox ran the command/, {}, { timeout: 5_000 })).toBeInTheDocument();
  }, 10_000);

  test("the first report completes both steps", async () => {
    routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": () => created(),
      "GET /api/enrollments/e1": () =>
        json(200, {
          expires_at: enrollment.expires_at,
          used_at: minutesAgo(1),
          machine: machine({ machine_id: "new", name: "newbox", last_seen_at: minutesAgo(0) }),
        }),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    expect(await within(dialog).findByText("newbox reported")).toBeInTheDocument();
    expect(within(dialog).getAllByText("(done)")).toHaveLength(2);
    expect(within(dialog).queryByText(/expires in/)).toBeNull();
  });

  test("Done closes the window, drops the command and returns the focus to Add machine", async () => {
    routeFetch({
      ...baseRoutes,
      "POST /api/enrollments": () => created(),
      "GET /api/enrollments/e1": () => json(200, { expires_at: enrollment.expires_at, used_at: null, machine: null }),
    });
    renderWithProviders("/machines");
    const dialog = await open();
    await within(dialog).findByText(enrollment.command);
    await userEvent.click(within(dialog).getByRole("button", { name: "Done" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(enrollment.command)).toBeNull();
    expect(screen.getByRole("button", { name: "Add machine" })).toHaveFocus();
  });
});

describe("the ⋯ menu", () => {
  test("quarantines the machine's ledger entries after asking, and the card then says so", async () => {
    let quarantined = false;
    const live = {
      quarantine_id: "q1",
      source_kind: "machine",
      source_id: "studio",
      project: null,
      reason: "from the panel",
      created_at: minutesAgo(0),
      lifted_at: null,
    };
    const fetchMock = routeFetch({
      "GET /api/machines": () => json(200, [reporting("studio")]),
      "GET /api/ledger/quarantine": () => json(200, quarantined ? [live] : []),
      "POST /api/ledger/quarantine": () => {
        quarantined = true;
        return json(201, live);
      },
    });
    renderWithProviders("/machines");
    await userEvent.click(await screen.findByRole("button", { name: "More actions for studio" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /Quarantine ledger/ }));
    const confirm = await screen.findByRole("dialog", { name: "Quarantine studio?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Quarantine ledger" }));

    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST" && String(init.body).includes("source_kind"));
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ source_kind: "machine", source_id: "studio" });
    expect(await within(screen.getByRole("article", { name: "studio" })).findByText("ledger quarantined")).toBeInTheDocument();
  });

  test("a revoked machine keeps the menu, so its ledger entries can still be quarantined", async () => {
    routeFetch({
      "GET /api/machines": () => json(200, [machine({ machine_id: "gone", name: "gone", revoked_at: minutesAgo(5) })]),
    });
    renderWithProviders("/machines");
    expect(await screen.findByRole("button", { name: "More actions for gone" })).toBeInTheDocument();
  });
});

describe("the knowledge base MCP card", () => {
  const setup = {
    name: "team-kb",
    url: "http://kb.test:4000/mcp",
    token_ref: "op://Home Lab/kb mcp/credential",
    commands: [
      { client: "token", label: "Token from 1Password (once per machine)", command: "op read 'op://Home Lab/kb mcp/credential'" },
      { client: "omp", label: "omp", command: "python3 -c 'omp' team-kb '{}'" },
      { client: "claude-code", label: "Claude Code", command: "claude mcp add-json --scope user team-kb '{}'" },
    ],
  };

  test("shows each command with its own copy button, also with no machines yet", async () => {
    const user = userEvent.setup();
    routeFetch({
      "GET /api/machines": () => json(200, []),
      "GET /api/kb/mcp-setup": () => json(200, setup),
    });
    renderWithProviders("/machines");

    const card = within(await screen.findByRole("region", { name: "Knowledge base MCP · team-kb" }));
    expect(card.getByRole("group", { name: "Claude Code" })).toHaveTextContent(setup.commands[2]!.command);
    await user.click(card.getByRole("button", { name: "Copy omp" }));
    expect(await navigator.clipboard.readText()).toBe(setup.commands[1]!.command);
  });

  test("is absent when the KB has no MCP server", async () => {
    routeFetch({
      "GET /api/machines": () => json(200, [reporting("mini")]),
      "GET /api/kb/mcp-setup": () => json(200, null),
    });
    renderWithProviders("/machines");
    await screen.findByRole("article", { name: "mini" });
    expect(screen.queryByRole("region", { name: /Knowledge base MCP/ })).toBeNull();
  });
});
