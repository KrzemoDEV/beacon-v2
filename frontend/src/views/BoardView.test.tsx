import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import { stubViewport } from "../test/viewport";
import {
  FakeEventSource,
  health,
  json,
  lease,
  machine,
  project,
  renderWithProviders,
  routeFetch,
  session,
  task,
} from "../test/fakes";
import { sessionStats, taskCounts } from "../test/sessionFakes";

const NOW = "2026-11-21T12:10:00Z";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  // Only the clock: ages ("2 min") are computed from it, the timers stay real.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(NOW));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Every query the page makes, with an empty answer unless a test says otherwise. */
function routes(overrides: Parameters<typeof routeFetch>[0] = {}) {
  return routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/sessions/stats": () => json(200, sessionStats()),
    "GET /api/tasks": () => json(200, []),
    "GET /api/tasks/counts": () => json(200, taskCounts()),
    "GET /api/machines": () => json(200, []),
    "GET /api/projects": () => json(200, []),
    "GET /api/health": () => json(200, health()),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 0, default_partition_rows: 0 }),
    "GET /api/ledger/quarantine": () => json(200, []),
    ...overrides,
  });
}

// The regions appear once the sessions have loaded, so they are awaited.
const monitor = () => screen.findByRole("region", { name: "Session monitor" });
const needsYou = () => screen.findByRole("region", { name: "Needs you" });
const tile = (name: string) => screen.findByRole("group", { name });

/** A session that waits for permission since `at`. */
function waiting(id: string, at: string, overrides = {}) {
  return session({
    session_id: id,
    status: "waiting",
    alerting: true,
    last_message: "Bash: rm -rf .pytest_cache",
    last_event_received_at: at,
    ...overrides,
  });
}

test("while the sessions load, the page keeps its shape with skeletons, not a bare 'Loading…'", () => {
  routes({ "GET /api/sessions": () => new Promise<Response>(() => {}) });
  renderWithProviders("/sessions");
  expect(screen.getByText("Loading sessions")).toBeInTheDocument();
  expect(screen.getByText("Loading the sessions summary")).toBeInTheDocument();
  expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
});

test("a failed read says what failed and offers Retry, with no board to mislead", async () => {
  routes({ "GET /api/sessions": () => json(500, { detail: "database is down" }) });
  renderWithProviders("/sessions");

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Could not load sessions");
  expect(alert).toHaveTextContent("database is down");
  expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Session monitor" })).not.toBeInTheDocument();
});

test("with no sessions the monitor says what to do, and nothing needs you", async () => {
  routes();
  renderWithProviders("/sessions");

  const empty = await monitor();
  expect(within(empty).getByText("No sessions yet")).toBeInTheDocument();
  expect(within(empty).getByRole("link", { name: "Add a machine" })).toHaveAttribute("href", "/machines");
  expect(within(await needsYou()).getByText("Nothing needs you")).toBeInTheDocument();
});

// --- the KPI tiles ----------------------------------------------------------------------------------

test("the tiles show the server's true counts, not a count of the list the page holds", async () => {
  routes({
    // The list is the newest page; the server knows of far more sessions.
    "GET /api/sessions": () => json(200, [waiting("s1", "2026-11-21T12:04:00Z")]),
    "GET /api/sessions/stats": () =>
      json(
        200,
        sessionStats({
          alerting: 12,
          oldest_alert_at: "2026-11-21T12:04:00Z",
          by_status: { working: 30, ready: 0, waiting: 7, error: 5, idle: 10, done: 48 },
        }),
      ),
  });
  renderWithProviders("/sessions");

  const needs = await tile("Needs you");
  expect(within(needs).getByText("12")).toBeInTheDocument();
  expect(within(needs).getByText("of 100 sessions")).toBeInTheDocument();
  expect(within(needs).getByText("Oldest waits")).toHaveTextContent("Oldest waits 6 min");

  const sessions = await tile("Sessions");
  expect(within(sessions).getByText("100")).toBeInTheDocument();
  expect(within(sessions).getByRole("img", { name: /30 working, 7 waiting, 5 error, 10 idle, 48 ended/ })).toBeInTheDocument();
});

test("Tasks by status is a chart with a sentence for a screen reader, and counts what is in flight", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/tasks/counts": () =>
      json(200, taskCounts({ queued: 2, assigned: 1, in_progress: 1, blocked: 1, review: 1, done: 9, failed: 1 })),
  });
  renderWithProviders("/sessions");

  const tasks = await tile("Tasks by status");
  // Assigned and in progress are one bar, "Active"; in flight is everything between queued and closed.
  expect(within(tasks).getByRole("img", { name: "Tasks by status: 2 queued, 2 active, 1 blocked, 1 review, 9 done, 1 failed" })).toBeInTheDocument();
  expect(within(tasks).getByText("4")).toBeInTheDocument();
  expect(within(tasks).getByText("in flight")).toBeInTheDocument();
});

test("the Projects tile lists the busiest projects with their sessions split by status", async () => {
  const zero = { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 };
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/projects": () => json(200, [project({ project_id: "p1", name: "billing-api" })]),
    "GET /api/sessions/stats": () =>
      json(
        200,
        sessionStats({
          by_status: { ...zero, working: 3, done: 1 },
          by_project: [{ project_id: "p1", stale: 0, by_status: { ...zero, working: 3, done: 1 } }],
        }),
      ),
  });
  renderWithProviders("/sessions");

  const projects = await tile("Projects");
  expect(within(projects).getByText("active · 4 sessions")).toBeInTheDocument();
  expect(await within(projects).findByText("billing-api")).toBeInTheDocument();
  expect(within(projects).getByRole("img", { name: "Sessions of billing-api: 3 working, 1 ended" })).toBeInTheDocument();
});

test("the Machines tile counts the machines reporting and names the quietest", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/machines": () =>
      json(200, [
        machine({ machine_id: "m1", name: "studio", last_seen_at: "2026-11-21T12:09:00Z" }),
        machine({ machine_id: "m2", name: "laptop", last_seen_at: "2026-11-20T17:10:00Z" }),
      ]),
  });
  renderWithProviders("/sessions");

  const machines = await tile("Machines");
  expect(within(machines).getByText("1")).toBeInTheDocument();
  expect(within(machines).getByText("/ 2")).toBeInTheDocument();
  expect(within(machines).getByText("laptop")).toBeInTheDocument();
  expect(within(machines).getByText(/off 19 h/)).toBeInTheDocument();
});

test("a tile whose data cannot be read says so without hiding the rest", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/tasks/counts": () => json(500, { detail: "boom" }),
  });
  renderWithProviders("/sessions");

  const tasks = await tile("Tasks by status");
  expect(within(tasks).getByRole("alert")).toHaveTextContent("boom");
  expect(await tile("Needs you")).toBeInTheDocument();
});

// --- Needs you -----------------------------------------------------------------------------------------

test("Needs you lists the alerting sessions, the longest wait first, on cards that name the status in words", async () => {
  routes({
    "GET /api/sessions": () =>
      json(200, [
        waiting("recent", "2026-11-21T12:08:00Z", { machine: "studio" }),
        session({ session_id: "quiet", machine: "quiet-box", status: "waiting", alerting: false }),
        waiting("long", "2026-11-21T12:00:00Z", { machine: "build-box", status: "error", last_message: "pytest: 3 failed" }),
      ]),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  const titles = within(card).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
  expect(titles).toEqual(["build-box/beacon", "studio/beacon"]);
  expect(within(card).getByText("10 min")).toBeInTheDocument();
  expect(within(card).getByText("error")).toBeInTheDocument();
  expect(within(card).getByText("waiting")).toBeInTheDocument();
});

test("a card offers Reply when the server says a reply would be accepted, Copy ID when it would not; both Ack", async () => {
  routes({
    "GET /api/sessions": () =>
      json(200, [
        waiting("w", "2026-11-21T12:08:00Z", { machine: "studio" }),
        // Not by status: a failed session can be replied to, and a waiting one that cannot is not offered Reply.
        waiting("e", "2026-11-21T12:06:00Z", { machine: "build-box", status: "error", last_message: "pytest: 3 failed" }),
        waiting("c", "2026-11-21T12:04:00Z", { machine: "codex-box", tool: "codex", can_reply: false, reply_blocked: "tool_unsupported" }),
        waiting("d", "2026-11-21T12:02:00Z", { machine: "off-box", status: "done", can_reply: false, reply_blocked: "directives_off" }),
      ]),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  expect(within(card).getByRole("link", { name: "Reply to studio \u00b7 beacon" })).toHaveAttribute("href", "/sessions/w");
  expect(within(card).getByRole("link", { name: "Reply to build-box \u00b7 beacon" })).toHaveAttribute("href", "/sessions/e");
  expect(within(card).queryByRole("link", { name: /Reply to codex-box/ })).not.toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Copy ID of codex-box \u00b7 beacon" })).toBeInTheDocument();
  expect(within(card).queryByRole("link", { name: /Reply to off-box/ })).not.toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Copy ID of off-box \u00b7 beacon" })).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Copy ID of studio \u00b7 beacon" })).not.toBeInTheDocument();
  expect(within(card).getAllByRole("button", { name: /^Ack/ })).toHaveLength(4);
});

test("a finished prompt stands out as your turn, with its answer, until it is acknowledged", async () => {
  const answer = { status: "ready", last_turn_kind: "finished", last_turn_message: "Two options: A or B?" } as const;
  routes({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "new", machine: "studio", alerting: true, ...answer }),
        session({ session_id: "seen", machine: "build-box", alerting: false, ...answer }),
      ]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ alerting: 1, by_status: { working: 0, ready: 2, waiting: 0, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  expect(within(card).getAllByRole("article")).toHaveLength(1);
  expect(within(card).getByText("your turn")).toHaveAttribute("data-solid");
  expect(within(card).getByText("Two options: A or B?")).toBeInTheDocument();

  // Both stay under the tab: an acknowledged one is still your turn, only quieter.
  await userEvent.click(within(await monitor()).getByRole("radio", { name: /^Your turn\s*2$/ }));
  const pills = within(await monitor()).getAllByText("your turn");
  expect(pills.map((pill) => pill.hasAttribute("data-solid"))).toEqual([true, false]);
});

test("a card says what a waiting session waits for, as the server says it", async () => {
  routes({
    "GET /api/sessions": () =>
      json(200, [
        waiting("p", "2026-11-21T12:08:00Z", { machine: "studio", waiting_for: "permission" }),
        waiting("i", "2026-11-21T12:06:00Z", { machine: "build-box", waiting_for: "input" }),
        // Words never decide: this one only talks about permission.
        waiting("t", "2026-11-21T12:04:00Z", { machine: "chatty", waiting_for: "input", last_message: "May I have permission to continue?" }),
      ]),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  const tags = (machine: string) =>
    // nosemgrep: detect-non-literal-regexp -- pattern built from code constants or escaped input, no ReDoS surface
    within(within(card).getByRole("heading", { name: new RegExp(`^${machine}`) }).closest("article")!);
  expect(tags("studio").getByText("asks permission")).toBeInTheDocument();
  expect(tags("build-box").getByText("waits for you")).toBeInTheDocument();
  expect(tags("chatty").getByText("waits for you")).toBeInTheDocument();
  expect(tags("chatty").queryByText("asks permission")).not.toBeInTheDocument();
});

test("ledger proposals waiting are counted under Needs you and link to Review", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 3, default_partition_rows: 0 }),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  expect(await within(card).findByText(/ledger proposals wait/)).toHaveTextContent("3 ledger proposals wait for your review");
  expect(within(card).getByRole("link", { name: /Open review/ })).toHaveAttribute("href", "/review");
});

test("with no proposals waiting the Needs you card has no Review line", async () => {
  routes({ "GET /api/sessions": () => json(200, [session()]) });
  renderWithProviders("/sessions");
  expect(within(await needsYou()).queryByRole("link", { name: /review/i })).not.toBeInTheDocument();
});

test("ack silences an alerting session everywhere and keeps its row", async () => {
  const alerting = waiting("s1", "2026-11-21T12:08:00Z");
  const fetchMock = routes({
    "GET /api/sessions": () => json(200, [alerting]),
    "POST /api/sessions/s1/ack": () => json(200, { ...alerting, alerting: false }),
  });
  renderWithProviders("/sessions");

  const row = (await within(await monitor()).findByText("waiting")).closest("tr")!;
  await userEvent.click(within(row).getByRole("button", { name: /^Ack/ }));

  expect(fetchMock).toHaveBeenCalledWith(
    "/api/sessions/s1/ack",
    expect.objectContaining({
      body: JSON.stringify({ seen_event_received_at: alerting.last_event_received_at }),
    }),
  );
  expect(within(row).queryByRole("button", { name: /^Ack/ })).not.toBeInTheDocument();
  expect(within(await needsYou()).getByText("Nothing needs you")).toBeInTheDocument();
  // An Ack silences the alert, it does not hide the session.
  expect(within(await monitor()).getByText("waiting")).toBeInTheDocument();
});

test("the Ack button goes with the alert, and the focus stays on the page, in the card it was in", async () => {
  const alerting = waiting("s1", "2026-11-21T12:08:00Z");
  routes({
    "GET /api/sessions": () => json(200, [alerting]),
    "POST /api/sessions/s1/ack": () => json(200, { ...alerting, alerting: false }),
  });
  renderWithProviders("/sessions");

  const card = await needsYou();
  const ack = within(card).getByRole("button", { name: /^Ack/ });
  ack.focus();
  await userEvent.click(ack);

  await vi.waitFor(() => expect(within(card).queryByRole("button", { name: /^Ack/ })).not.toBeInTheDocument());
  await vi.waitFor(() => expect(card).toHaveFocus());
});

test("a failed Ack says why and leaves the session needing you", async () => {
  routes({
    "GET /api/sessions": () => json(200, [waiting("s1", "2026-11-21T12:08:00Z")]),
    "POST /api/sessions/s1/ack": () => json(404, { detail: "unknown session" }),
  });
  renderWithProviders("/sessions");

  await userEvent.click(await within(await needsYou()).findByRole("button", { name: /^Ack/ }));

  expect(await within(await needsYou()).findByRole("alert")).toHaveTextContent("unknown session");
  expect(within(await needsYou()).getByRole("button", { name: /^Ack/ })).toBeEnabled();
});

// --- the monitor ------------------------------------------------------------------------------------------

test("a row shows the status in words, when it last reported, the machine, the project and the message", async () => {
  routes({
    "GET /api/sessions": () =>
      json(200, [session({ project: "mopla", last_turn_kind: "prompt", last_turn_message: "run the tests" })]),
  });
  renderWithProviders("/sessions");

  const row = (await within(await monitor()).findByText("mopla")).closest("tr")!;
  expect(within(row).getByText("working")).toBeInTheDocument();
  expect(within(row).getByText("mac-mini")).toBeInTheDocument();
  expect(within(row).getByText("Prompt")).toBeInTheDocument();
  expect(within(row).getByText("run the tests")).toBeInTheDocument();
  // 12:00:00 against the 12:10:00 clock.
  expect(within(row).getByText("10 min ago")).toBeInTheDocument();
});

test("a row shows the task the session holds, and opens the session", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "s1", machine: "studio" })]),
    "GET /api/tasks": () =>
      json(200, [task({ task_id: "t9", title: "Fix flaky invoice test", status: "in_progress", assignment: lease({ session_id: "s1", task_id: "t9" }) })]),
  });
  renderWithProviders("/sessions");

  const row = (await within(await monitor()).findByRole("link", { name: "studio, open session" })).closest("tr")!;
  expect(within(row).getByRole("link", { name: /Fix flaky invoice test/ })).toHaveAttribute("href", "/tasks/t9");
  expect(within(row).getByRole("link", { name: "studio, open session" })).toHaveAttribute("href", "/sessions/s1");
});

test("a stale session is a hollow 'stale' pill, not the status it last reported", async () => {
  routes({ "GET /api/sessions": () => json(200, [session({ status: "working", stale: true })]) });
  renderWithProviders("/sessions");

  const row = (await within(await monitor()).findByText("stale")).closest("tr")!;
  expect(within(row).queryByText("working")).not.toBeInTheDocument();
  expect(row).toHaveAttribute("data-dim");
});

test("a session in a project links to the project", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session({ project: "mopla", project_id: "p1" })]),
    "GET /api/projects": () => json(200, [project({ project_id: "p1", slug: "mopla", name: "mopla" })]),
  });
  renderWithProviders("/sessions");

  expect(await within(await monitor()).findByRole("link", { name: "mopla" })).toHaveAttribute("href", "/projects/mopla");
});

test("the status tabs show the server's counts and filter the rows", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "a", machine: "alpha", status: "working" }),
        session({ session_id: "b", machine: "beta", status: "waiting", alerting: true }),
      ]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ alerting: 1, by_status: { working: 1, ready: 0, waiting: 1, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  expect(await within(tabs).findByRole("radio", { name: /^All\s*2$/ })).toBeChecked();
  expect(within(tabs).getByRole("radio", { name: /^Working\s*1$/ })).toBeInTheDocument();

  await user.click(within(tabs).getByRole("radio", { name: /^Waiting/ }));

  const table = within(await monitor()).getByRole("table");
  expect(within(table).getByText("beta")).toBeInTheDocument();
  expect(within(table).queryByText("alpha")).not.toBeInTheDocument();
});

test("when the server has more sessions than the list holds, a status tab asks it for that status", async () => {
  const user = userEvent.setup();
  const fetchMock = routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "recent", machine: "recent-box", status: "working" })]),
    "GET /api/sessions?status=done": () =>
      json(200, [session({ session_id: "old", machine: "old-box", status: "done" })]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 600 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Ended\s*600$/ }));

  expect(await within(await monitor()).findByText("old-box")).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/sessions?status=done", expect.anything());
});

test("a status tab that waits for the server's list shows it loading, not the empty page's partial list", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "recent", status: "working" })]),
    "GET /api/sessions?status=done": () => new Promise<Response>(() => {}),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 600 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Ended\s*600$/ }));

  expect(await within(await monitor()).findByText("Loading the ended sessions")).toBeInTheDocument();
  expect(within(await monitor()).queryByText("No ended sessions")).not.toBeInTheDocument();
});

test("a status tab whose list cannot be read says so with Retry, and Retry reads it again", async () => {
  const user = userEvent.setup();
  let fail = true;
  routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "recent", status: "working" })]),
    "GET /api/sessions?status=done": () =>
      fail ? json(500, { detail: "database is down" }) : json(200, [session({ session_id: "old", machine: "old-box", status: "done" })]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 600 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Ended\s*600$/ }));

  expect(await within(await monitor()).findByRole("alert")).toHaveTextContent("Could not load the ended sessions");
  // Not the empty tab's "No ended sessions": the list is unknown, not empty.
  expect(within(await monitor()).queryByText("No ended sessions")).not.toBeInTheDocument();

  fail = false;
  await user.click(within(await monitor()).getByRole("button", { name: "Retry" }));
  expect(await within(await monitor()).findByText("old-box")).toBeInTheDocument();
  expect(within(await monitor()).queryByRole("alert")).not.toBeInTheDocument();
});

test("a machine whose list cannot be read says so instead of showing the page's partial list as complete", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "n", machine: "alpha" }), session({ session_id: "m", machine: "beta" })]),
    "GET /api/sessions?machine=alpha": () => json(500, { detail: "database is down" }),
    "GET /api/sessions/stats": () =>
      json(
        200,
        sessionStats({
          by_status: { working: 3, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 },
          by_machine: [machineShare("alpha", { working: 2 }), machineShare("beta", { working: 1 })],
        }),
      ),
  });
  renderWithProviders("/sessions?machine=alpha");

  expect(await within(await monitor()).findByRole("alert")).toHaveTextContent("Could not load the sessions on alpha");
});

test("a tab with no sessions says so and offers all of them", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () => json(200, [session({ status: "working" })]),
    "GET /api/sessions/stats": () => json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(within(tabs).getByRole("radio", { name: /^Error/ }));

  expect(await within(await monitor()).findByRole("status")).toHaveTextContent("No error sessions");
  await user.click(screen.getByRole("button", { name: "Show all sessions" }));
  expect(within(await monitor()).getByRole("table")).toBeInTheDocument();
});

test("a streamed session update replaces its row, and the counts frame that follows it sets the counts", async () => {
  const fetchMock = routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/sessions/stats": () => json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions");
  act(() => FakeEventSource.latest().emit("hello", {}));
  await within(await monitor()).findByText("working");
  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await within(tabs).findByRole("radio", { name: /^Working\s*1$/ });
  const statsCalls = () => fetchMock.mock.calls.filter(([url]) => url === "/api/sessions/stats").length;
  const before = statsCalls();

  const update = session({
    status: "waiting",
    alerting: true,
    last_message: "Claude needs your permission to use Bash",
    last_event_received_at: "2026-11-21T12:01:00Z",
  });
  act(() => FakeEventSource.latest().emit("session", { type: "session", session: update }));
  expect(await within(await monitor()).findByText("waiting")).toBeInTheDocument();
  const stats = sessionStats({ alerting: 1, by_status: { working: 0, ready: 0, waiting: 1, error: 0, idle: 0, done: 0 } });
  act(() => FakeEventSource.latest().emit("session_stats", { type: "session_stats", stats }));

  // The frame's numbers are the tabs' and tiles': nothing asks the server for them, then or later.
  expect(await within(tabs).findByRole("radio", { name: /^Waiting\s*1$/ })).toBeInTheDocument();
  expect(within(tabs).getByRole("radio", { name: /^Working\s*0$/ })).toBeInTheDocument();
  expect(await screen.findByRole("group", { name: "Needs you" })).toHaveTextContent("1");
  await new Promise((resolve) => setTimeout(resolve, 1500));
  expect(statsCalls()).toBe(before);
  expect(within(tabs).getByRole("radio", { name: /^Waiting\s*1$/ })).toBeInTheDocument();
});

test("a counts frame is not overwritten by an older read that was already on its way", async () => {
  // `hello` starts a read of the counts; a `session_stats` frame computed after it arrives first;
  // the read, which saw the database before the frame, then answers with the older numbers.
  const onItsWay: ((response: Response) => void)[] = [];
  let reads = 0;
  const older = sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 } });
  routes({
    "GET /api/sessions": () => json(200, [session()]),
    "GET /api/sessions/stats": () => {
      reads += 1;
      if (reads === 1) return json(200, older);
      return new Promise<Response>((resolve) => onItsWay.push(resolve));
    },
  });
  renderWithProviders("/sessions");
  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await within(tabs).findByRole("radio", { name: /^Working\s*1$/ });
  act(() => FakeEventSource.latest().emit("hello", {}));
  await vi.waitFor(() => expect(onItsWay.length).toBeGreaterThan(0));

  const newer = sessionStats({ alerting: 1, by_status: { working: 0, ready: 0, waiting: 1, error: 0, idle: 0, done: 0 } });
  act(() => FakeEventSource.latest().emit("session_stats", { type: "session_stats", stats: newer }));
  await within(tabs).findByRole("radio", { name: /^Waiting\s*1$/ });
  await act(async () => onItsWay.forEach((answer) => answer(json(200, older))));
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(within(tabs).getByRole("radio", { name: /^Waiting\s*1$/ })).toBeInTheDocument();
  expect(within(tabs).getByRole("radio", { name: /^Working\s*0$/ })).toBeInTheDocument();
});

test("the status tab lives in the address: choosing one writes it, opening a link picks it", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "a", machine: "alpha", status: "working" }),
        session({ session_id: "b", machine: "beta", status: "error" }),
      ]),
  });
  const { router } = renderWithProviders("/sessions?status=error");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  expect(within(tabs).getByRole("radio", { name: /^Error/ })).toBeChecked();
  expect(within(within(await monitor()).getByRole("table")).queryByText("alpha")).not.toBeInTheDocument();

  await user.click(within(tabs).getByRole("radio", { name: /^All/ }));
  expect(router.state.location.search).toBe("");
  await user.click(within(tabs).getByRole("radio", { name: /^Working/ }));
  expect(router.state.location.search).toBe("?status=working");
});

test("an unknown status in the address shows every session", async () => {
  routes({ "GET /api/sessions": () => json(200, [session({ machine: "alpha" })]) });
  renderWithProviders("/sessions?status=bogus");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  expect(within(tabs).getByRole("radio", { name: /^All/ })).toBeChecked();
});

test("a session frame keeps a status tab's own list current without reading it again", async () => {
  const stuck = waiting("w", "2026-11-21T12:08:00Z", { machine: "studio" });
  const fetchMock = routes({
    "GET /api/sessions": () => json(200, [stuck]),
    "GET /api/sessions?status=waiting": () => json(200, [stuck]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ alerting: 1, by_status: { working: 0, ready: 0, waiting: 600, error: 0, idle: 0, done: 0 } })),
  });
  const user = userEvent.setup();
  renderWithProviders("/sessions");
  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Waiting\s*600$/ }));
  await within(await monitor()).findByRole("link", { name: "studio, open session" });
  const listCalls = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("status=waiting")).length;
  const before = listCalls();

  // Another waiting session arrives; the first goes back to work.
  const arrived = waiting("n", "2026-11-21T12:09:00Z", { machine: "build-box" });
  act(() => FakeEventSource.latest().emit("session", { type: "session", session: arrived }));
  act(() => FakeEventSource.latest().emit("session", { type: "session", session: { ...stuck, status: "working", alerting: false } }));

  const table = within(await monitor()).getByRole("table");
  expect(await within(table).findByRole("link", { name: "build-box, open session" })).toBeInTheDocument();
  expect(within(table).queryByRole("link", { name: "studio, open session" })).not.toBeInTheDocument();
  expect(listCalls()).toBe(before);
});

test("leaving the table puts a status tab's own list back in order, not only the page's", async () => {
  const x = waiting("x", "2026-11-21T12:08:00Z", { machine: "x-box" });
  const y = waiting("y", "2026-11-21T12:05:00Z", { machine: "y-box" });
  routes({
    "GET /api/sessions": () => json(200, [x, y]),
    "GET /api/sessions?status=waiting": () => json(200, [x, y]),
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ alerting: 2, by_status: { working: 0, ready: 0, waiting: 600, error: 0, idle: 0, done: 0 } })),
  });
  const user = userEvent.setup();
  renderWithProviders("/sessions");
  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Waiting\s*600$/ }));
  const table = within(await monitor()).getByRole("table");
  await within(table).findByRole("link", { name: "y-box, open session" });
  const order = () => within(table).getAllByRole("link", { name: /open session/ }).map((link) => link.getAttribute("aria-label")?.split(",")[0]);

  // With the pointer over the table a row stays where it is although it is now the newest...
  await user.hover(table.closest(".sess-table-wrap") as HTMLElement);
  act(() => FakeEventSource.latest().emit("session", { type: "session", session: { ...y, last_event_received_at: "2026-11-21T12:09:00Z" } }));
  await vi.waitFor(() => expect(order()).toEqual(["x-box", "y-box"]));

  // ...and leaving puts the list in order again.
  await user.unhover(table.closest(".sess-table-wrap") as HTMLElement);
  await vi.waitFor(() => expect(order()).toEqual(["y-box", "x-box"]));
});

test("an Ack on a status tab that asks the server for its list shows in that list", async () => {
  const user = userEvent.setup();
  const alerting = waiting("w", "2026-11-21T12:08:00Z", { machine: "studio" });
  let acked = false;
  routes({
    "GET /api/sessions": () => json(200, [alerting]),
    "GET /api/sessions?status=waiting": () => json(200, [acked ? { ...alerting, alerting: false } : alerting]),
    "POST /api/sessions/w/ack": () => {
      acked = true;
      return json(200, { ...alerting, alerting: false });
    },
    "GET /api/sessions/stats": () =>
      json(200, sessionStats({ alerting: 1, by_status: { working: 0, ready: 0, waiting: 600, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions");

  const tabs = await within(await monitor()).findByRole("radiogroup", { name: "Sessions by status" });
  await user.click(await within(tabs).findByRole("radio", { name: /^Waiting\s*600$/ }));
  const row = (await within(await monitor()).findByRole("link", { name: "studio, open session" })).closest("tr")!;
  await user.click(within(row).getByRole("button", { name: /^Ack/ }));

  await vi.waitFor(() => expect(within(row).queryByRole("button", { name: /^Ack/ })).not.toBeInTheDocument());
});

test("a session's own words are text, never markup", async () => {
  routes({
    "GET /api/sessions": () =>
      json(200, [session({ status: "idle", last_turn_kind: "finished", last_turn_message: "<img src=x onerror=alert(1)> **done**" })]),
  });
  renderWithProviders("/sessions");

  const row = (await monitor()).querySelector("tbody tr")!;
  expect(row.querySelector("img")).toBeNull();
  expect(row).toHaveTextContent("<img src=x onerror=alert(1)> done");
});

test("Quarantine is offered for a session in a project only", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "in", machine: "alpha", project_id: "p1" }),
        session({ session_id: "out", machine: "beta", project_id: null }),
      ]),
  });
  renderWithProviders("/sessions");

  const inProject = (await within(await monitor()).findByText("alpha")).closest("tr")!;
  const outside = within(await monitor()).getByText("beta").closest("tr")!;
  // Every session can be archived; only one in a project has a ledger to quarantine.
  await user.click(within(outside).getByRole("button", { name: /More actions/ }));
  expect(await screen.findByRole("menuitem", { name: "Archive…" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /Quarantine ledger/ })).not.toBeInTheDocument();
  await user.keyboard("{Escape}");

  await user.click(within(inProject).getByRole("button", { name: /More actions/ }));
  expect(await screen.findByRole("menuitem", { name: /Quarantine ledger/ })).toBeInTheDocument();
});

test("a session whose ledger is quarantined says so on its row", async () => {
  routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "s1" })]),
    "GET /api/ledger/quarantine": () =>
      json(200, [
        { quarantine_id: "q1", source_kind: "session", source_id: "s1", project: null, reason: "", created_at: NOW, lifted_at: null },
      ]),
  });
  renderWithProviders("/sessions");

  expect(await within(await monitor()).findByText("ledger quarantined")).toBeInTheDocument();
});

test("a monitor row copies its session's ID without opening the session", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () =>
      json(200, [session({ session_id: "01a25288-09e2-7551-a1c0-da5be035e8f2", machine: "studio", project: "mopla" })]),
  });
  renderWithProviders("/sessions");

  await user.click(await within(await monitor()).findByRole("button", { name: "Copy ID of studio \u00b7 mopla" }));
  expect(await navigator.clipboard.readText()).toBe("01a25288-09e2-7551-a1c0-da5be035e8f2");
  expect(screen.getByRole("heading", { name: "Session monitor" })).toBeInTheDocument();
});

test("closes the stream when the board goes away", () => {
  routes();
  const { unmount } = renderWithProviders("/sessions");
  unmount();
  expect(FakeEventSource.latest().closed).toBe(true);
});

// --- a phone ----------------------------------------------------------------------------------------------

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));

  const phoneSessions = () => [
    waiting("w", "2026-11-21T12:08:00Z", { machine: "studio" }),
    session({ session_id: "work", machine: "field-box", status: "working" }),
    session({ session_id: "fin", machine: "done-box", status: "done" }),
  ];

  test("opens on Needs you, then what is working now, with 44 px actions", async () => {
    routes({ "GET /api/sessions": () => json(200, phoneSessions()) });
    renderWithProviders("/sessions");

    const tabs = await screen.findByRole("radiogroup", { name: "Show sessions" });
    expect(within(tabs).getByRole("radio", { name: /^Needs you/ })).toBeChecked();
    expect(screen.getByRole("heading", { name: "Needs you" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Working now" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /field-box/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /done-box/ })).not.toBeInTheDocument();
    // The big target is the phone's: Ack is `lg`.
    expect(screen.getByRole("button", { name: /^Ack/ })).toHaveAttribute("data-size", "lg");
  });

  test("the tabs switch between the lists", async () => {
    const user = userEvent.setup();
    routes({ "GET /api/sessions": () => json(200, phoneSessions()) });
    renderWithProviders("/sessions");

    const tabs = await screen.findByRole("radiogroup", { name: "Show sessions" });
    await user.click(within(tabs).getByRole("radio", { name: /^All/ }));
    expect(screen.getByRole("heading", { name: "All sessions" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /done-box/ })).toBeInTheDocument();

    await user.click(within(tabs).getByRole("radio", { name: /^Working/ }));
    expect(screen.queryByRole("heading", { name: "Needs you" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /field-box/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /done-box/ })).not.toBeInTheDocument();
  });

  test("with nothing that needs you the first screen says so and still shows the work", async () => {
    routes({ "GET /api/sessions": () => json(200, [session({ machine: "field-box" })]) });
    renderWithProviders("/sessions");

    expect(await screen.findByText("Nothing needs you")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /field-box/ })).toBeInTheDocument();
  });

  test("the review band is short, and the strip names the Working tile instead of Sessions", async () => {
    routes({
      "GET /api/sessions": () => json(200, phoneSessions()),
      "GET /api/ledger/health": () => json(200, { pending_reviews: 3, default_partition_rows: 0 }),
      "GET /api/sessions/stats": () => json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 1, error: 0, idle: 0, done: 1 } })),
    });
    renderWithProviders("/sessions");

    expect(await screen.findByText(/ledger proposals wait/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review →" })).toHaveAttribute("href", "/review");
    expect(await tile("Working")).toHaveTextContent("of 3");
  });

  test("the filter lives in the address", async () => {
    const user = userEvent.setup();
    routes({ "GET /api/sessions": () => json(200, phoneSessions()) });
    const { router } = renderWithProviders("/sessions?show=all");

    const tabs = await screen.findByRole("radiogroup", { name: "Show sessions" });
    expect(within(tabs).getByRole("radio", { name: /^All/ })).toBeChecked();
    await user.click(within(tabs).getByRole("radio", { name: /^Working/ }));
    expect(router.state.location.search).toBe("?show=working");
    await user.click(within(tabs).getByRole("radio", { name: /^Needs you/ }));
    expect(router.state.location.search).toBe("");
  });

  test("Working now says it loads, then that it could not be read, when the server's list is needed", async () => {
    const user = userEvent.setup();
    let fail = true;
    routes({
      "GET /api/sessions": () => json(200, [session({ session_id: "recent", machine: "field-box", status: "working" })]),
      "GET /api/sessions?status=working": () =>
        fail ? json(500, { detail: "database is down" }) : json(200, [session({ session_id: "w2", machine: "second-box", status: "working" })]),
      "GET /api/sessions/stats": () =>
        json(200, sessionStats({ by_status: { working: 2, ready: 0, waiting: 0, error: 0, idle: 0, done: 600 } })),
    });
    renderWithProviders("/sessions?show=working");

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the working sessions");
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: /second-box/ })).toBeInTheDocument();
  });

  test("a status the server is still reading shows a skeleton, not the page's partial list", async () => {
    routes({
      "GET /api/sessions": () => json(200, [session({ session_id: "recent", machine: "field-box", status: "working" })]),
      "GET /api/sessions?status=working": () => new Promise<Response>(() => {}),
      "GET /api/sessions/stats": () =>
        json(200, sessionStats({ by_status: { working: 2, ready: 0, waiting: 0, error: 0, idle: 0, done: 600 } })),
    });
    renderWithProviders("/sessions?show=working");

    expect(await screen.findByText("Loading the working sessions")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /field-box/ })).not.toBeInTheDocument();
  });

  test("acking the last alert stays on Needs you, which then says nothing needs you", async () => {
    const user = userEvent.setup();
    const alerting = waiting("w", "2026-11-21T12:08:00Z", { machine: "studio" });
    routes({
      "GET /api/sessions": () => json(200, [alerting, session({ session_id: "work", machine: "field-box" })]),
      "POST /api/sessions/w/ack": () => json(200, { ...alerting, alerting: false }),
    });
    renderWithProviders("/sessions");

    await user.click(await screen.findByRole("button", { name: /^Ack/ }));

    expect(await screen.findByText("Nothing needs you")).toBeInTheDocument();
    expect(within(screen.getByRole("radiogroup", { name: "Show sessions" })).getByRole("radio", { name: /^Needs you/ })).toBeChecked();
  });

  test("a card copies its session's ID", async () => {
    const user = userEvent.setup();
    routes({
      "GET /api/sessions": () =>
        json(200, [
          waiting("01a25288-09e2", "2026-11-21T12:08:00Z", {
            machine: "studio",
            project: "mopla",
            status: "error",
            can_reply: false,
            reply_blocked: "directives_off",
          }),
        ]),
    });
    renderWithProviders("/sessions");

    await user.click(await screen.findByRole("button", { name: "Copy ID of studio \u00b7 mopla" }));
    expect(await navigator.clipboard.readText()).toBe("01a25288-09e2");
  });
});

// --- a machine's sessions ----------------------------------------------------------------------------

const machineShare = (machine: string, by_status: Partial<ReturnType<typeof sessionStats>["by_status"]>) => ({
  machine,
  stale: 0,
  alerting: 0,
  oldest_alert_at: null,
  by_status: { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0, ...by_status },
});

test("?machine= shows one machine's sessions under a chip that removes the filter", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () =>
      json(200, [
        session({ session_id: "a", machine: "alpha", status: "working" }),
        waiting("b", "2026-11-21T12:08:00Z", { machine: "beta" }),
        session({ session_id: "c", machine: "beta", status: "idle" }),
      ]),
    "GET /api/sessions/stats": () =>
      json(
        200,
        sessionStats({
          by_status: { working: 1, ready: 0, waiting: 1, error: 0, idle: 1, done: 0 },
          by_machine: [machineShare("alpha", { working: 1 }), machineShare("beta", { waiting: 1, idle: 1 })],
        }),
      ),
  });
  const { router } = renderWithProviders("/sessions?machine=beta&status=waiting");

  const table = within(await monitor()).getByRole("table");
  expect(await within(table).findByRole("link", { name: "beta, open session" })).toBeInTheDocument();
  expect(within(table).queryByRole("link", { name: "alpha, open session" })).not.toBeInTheDocument();
  // Counts are the machine's: All = its two sessions, not the fleet's three.
  const tabs = within(await monitor()).getByRole("radiogroup", { name: "Sessions by status" });
  expect(await within(tabs).findByRole("radio", { name: /^All\s*2$/ })).toBeInTheDocument();
  // Needs you lists only its sessions.
  const card = await needsYou();
  expect(within(card).getByRole("heading", { name: /^beta/ })).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: /^Machine \u00b7 beta/ }));

  // The chip goes, the status tab stays in the address, every machine is back.
  expect(router.state.location.search).toBe("?status=waiting");
  expect(screen.queryByRole("button", { name: /^Machine \u00b7/ })).not.toBeInTheDocument();
});

test("a machine with more sessions than the page holds asks the server for its own list", async () => {
  const mine = [session({ session_id: "old", machine: "alpha", status: "done" })];
  const fetchMock = routes({
    "GET /api/sessions": () => json(200, [session({ session_id: "new", machine: "beta" })]),
    "GET /api/sessions?machine=alpha": () => json(200, mine),
    "GET /api/sessions/stats": () =>
      json(
        200,
        sessionStats({
          by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 1 },
          by_machine: [machineShare("alpha", { done: 1 }), machineShare("beta", { working: 1 })],
        }),
      ),
  });
  renderWithProviders("/sessions?machine=alpha");

  const table = within(await monitor()).getByRole("table");
  expect(await within(table).findByRole("link", { name: "alpha, open session" })).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/sessions?machine=alpha", expect.anything());
});

test("removing the machine filter leaves the focus on the board, not on the page's top", async () => {
  const user = userEvent.setup();
  routes({ "GET /api/sessions": () => json(200, [session({ machine: "beta" })]) });
  renderWithProviders("/sessions?machine=beta");

  const chip = await screen.findByRole("button", { name: /^Machine \u00b7 beta/ });
  await user.click(chip);

  expect(chip).not.toBeInTheDocument();
  await vi.waitFor(() => expect(document.querySelector(".sess-board")).toHaveFocus());
});

test("the empty states' own buttons leave the focus on the board when they remove themselves", async () => {
  const user = userEvent.setup();
  routes({ "GET /api/sessions": () => json(200, [session({ machine: "alpha" })]) });
  renderWithProviders("/sessions?machine=ghost");

  const showAllMachines = await within(await monitor()).findByRole("button", { name: "Show all machines" });
  await user.click(showAllMachines);
  expect(showAllMachines).not.toBeInTheDocument();
  await vi.waitFor(() => expect(document.querySelector(".sess-board")).toHaveFocus());
});

test("Show all sessions, on a tab with no sessions, leaves the focus on the board", async () => {
  const user = userEvent.setup();
  routes({
    "GET /api/sessions": () => json(200, [session({ status: "working" })]),
    "GET /api/sessions/stats": () => json(200, sessionStats({ by_status: { working: 1, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 } })),
  });
  renderWithProviders("/sessions?status=error");

  const showAll = await screen.findByRole("button", { name: "Show all sessions" });
  await user.click(showAll);
  expect(showAll).not.toBeInTheDocument();
  await vi.waitFor(() => expect(document.querySelector(".sess-board")).toHaveFocus());
});

test("a machine nothing is known about says so, with a way back to every machine", async () => {
  const user = userEvent.setup();
  routes({ "GET /api/sessions": () => json(200, [session({ machine: "alpha" })]) });
  const { router } = renderWithProviders("/sessions?machine=ghost");

  const empty = await monitor();
  expect(await within(empty).findByText("No sessions on ghost")).toBeInTheDocument();
  await user.click(within(empty).getByRole("button", { name: "Show all machines" }));
  expect(router.state.location.search).toBe("");
});

test("something that is not a machine name in the address is ignored", async () => {
  routes({ "GET /api/sessions": () => json(200, [session({ machine: "alpha" })]) });
  renderWithProviders("/sessions?machine=../etc");

  expect(await within(await monitor()).findByRole("link", { name: "alpha, open session" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Machine \u00b7/ })).not.toBeInTheDocument();
});
