import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { AuditCounts } from "../../api/audit";
import {
  FakeEventSource,
  auditCounts,
  auditRow,
  json,
  renderWithProviders,
  routeFetch,
} from "../../test/fakes";
import { stubViewport } from "../../test/viewport";

// Today is Sun 13 Dec 2026, 19:00, in the reader's zone: the day headings and the clocks do not
// depend on when the suite runs. Only Date is faked, so timers and promises behave.
const NOW = new Date(2026, 11, 13, 19, 0, 0);
const at = (day: number, hour: number, minute = 0, second = 0) =>
  new Date(2026, 11, day, hour, minute, second).toISOString();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const LIST = "GET /api/audit?limit=50";
const COUNTS = "GET /api/audit/counts";

const COUNTED: AuditCounts = auditCounts({
  total: 4821,
  by_outcome: { ok: 4687, error: 38, denied: 90, refused: 6 },
  by_actor_kind: {
    human: 612,
    orchestrator: 400,
    policy: 18,
    session: 1904,
    machine: 1500,
    agent_conn: 102,
    kb: 96,
    system: 189,
  },
});

/** The calls to the audit API, as "path?query" strings. */
function requested(calls: readonly (readonly unknown[])[]): string[] {
  return calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/audit"));
}

test("rows are grouped under Today, Yesterday and Earlier, each with how many it holds", async () => {
  routeFetch({
    [LIST]: () =>
      json(200, [
        auditRow({ id: 5, at: at(13, 18, 49, 7), action: "task.create" }),
        auditRow({ id: 4, at: at(13, 9, 0, 0), action: "task.update" }),
        auditRow({ id: 3, at: at(12, 22, 5, 3), action: "task.cancel" }),
        auditRow({ id: 2, at: at(10, 12), action: "machine.revoke" }),
      ]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const table = await screen.findByRole("table", { name: "Audit log" });
  const headings = within(table).getAllByRole("rowheader");
  expect(headings.map((heading) => heading.textContent)).toEqual([
    "Today · Sun 13 Dec",
    "Yesterday · Sat 12 Dec",
    "Earlier",
  ]);
  // Today and yesterday are clocks, an older day is a date.
  expect(within(table).getByText("18:49:07")).toBeInTheDocument();
  expect(within(table).getByText("22:05:03")).toBeInTheDocument();
  expect(within(table).getByText("10 Dec")).toBeInTheDocument();
});

test("every row of the table holds only cells, the day headings too", async () => {
  routeFetch({
    [LIST]: () => json(200, [auditRow({ id: 2, at: at(13, 12) }), auditRow({ id: 1, at: at(12, 12) })]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const table = await screen.findByRole("table", { name: "Audit log" });
  const rows = within(table).getAllByRole("row");
  expect(rows.length).toBeGreaterThan(3);
  for (const row of rows) {
    for (const child of Array.from(row.children)) {
      expect(["cell", "columnheader", "rowheader"], row.textContent ?? "").toContain(child.getAttribute("role"));
    }
  }
});

test("a row says who did what to which target, with the outcome as a word", async () => {
  routeFetch({
    [LIST]: () =>
      json(200, [
        auditRow({
          id: 9,
          at: at(13, 18, 30),
          actor_kind: "orchestrator",
          actor_id: "orchestrator",
          action: "proposal.executed",
          target: "prop-77aa",
          outcome: "refused",
          detail: "read_untrusted=true",
        }),
        auditRow({
          id: 8,
          at: at(13, 18, 0),
          actor_kind: "agent_conn",
          actor_id: "studio",
          action: "agent.connect",
          target: "m-1",
          outcome: "ok",
          detail: null,
          payload_digest: "sha256:1d7e3a9c05b2",
        }),
      ]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const refused = (await screen.findByRole("button", { name: "proposal.executed" })).closest("[role=row]")!;
  expect(within(refused as HTMLElement).getByText("refused")).toBeInTheDocument();
  // orchestrator and policy are both "ai" in the chips; the actor id is shown as it is stored.
  expect(refused).toHaveTextContent("ai");
  expect(refused).toHaveTextContent("orchestrator");
  // The target is typed from the action's prefix: a proposal.
  expect(refused).toHaveTextContent("proposal:prop-77aa");
  expect(refused).toHaveTextContent("read_untrusted=true");
  expect(refused).toHaveTextContent("#9");

  const connected = screen.getByRole("button", { name: "agent.connect" }).closest("[role=row]")!;
  // agent_conn is grouped under machine, and a row with no detail shows its digest.
  expect(connected).toHaveTextContent("machine");
  expect(connected).toHaveTextContent("machine:m-1");
  expect(connected).toHaveTextContent("sha256:1d7e3a9c05b2");
});

test("an actor kind the panel does not know is still shown, under its own word", async () => {
  routeFetch({
    [LIST]: () => json(200, [auditRow({ actor_kind: "anonymous", actor_id: "192.0.2.1", action: "auth.login", outcome: "denied" })]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const row = (await screen.findByRole("button", { name: "auth.login" })).closest("[role=row]")!;
  expect(row).toHaveTextContent("anonymous");
  expect(row).toHaveTextContent("192.0.2.1");
});

test("an entry with nothing to target or say has no 'null' on it", async () => {
  routeFetch({
    [LIST]: () => json(200, [auditRow({ target: null, detail: null, payload_digest: null })]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const row = (await screen.findByRole("button", { name: "task.create" })).closest("[role=row]")!;
  expect(row).not.toHaveTextContent("null");
  expect(within(row as HTMLElement).getByText("—")).toBeInTheDocument();
});

test("the tabs and chips show the server's true totals, and the footer says how many are shown", async () => {
  routeFetch({
    [LIST]: () => json(200, [auditRow({ id: 2 }), auditRow({ id: 1 })]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");
  await screen.findByRole("table");

  const outcome = screen.getByRole("radiogroup", { name: "Outcome" });
  expect(within(outcome).getByRole("radio", { name: /^All\s*4,?821$/ })).toBeChecked();
  expect(within(outcome).getByRole("radio", { name: /^Errors\s*38$/ })).toBeInTheDocument();
  // Denied counts refused too.
  expect(within(outcome).getByRole("radio", { name: /^Denied\s*96$/ })).toBeInTheDocument();
  expect(within(outcome).getByRole("radio", { name: /^OK\s*4,?687$/ })).toBeInTheDocument();

  const actors = screen.getByRole("group", { name: "Actor" });
  expect(within(actors).getByRole("checkbox", { name: /^Anyone/ })).toBeChecked();
  expect(within(actors).getByRole("checkbox", { name: /^AI\s*418$/ })).not.toBeChecked();
  expect(within(actors).getByRole("checkbox", { name: /^Machine\s*1,?602$/ })).toBeInTheDocument();

  expect(screen.getByText(/Showing/)).toHaveTextContent("Showing 2 of 4,821");
});

test("choosing a tab and a chip asks the server, and the choice is in the address", async () => {
  const fetchMock = routeFetch({
    [LIST]: () => json(200, [auditRow()]),
    [COUNTS]: () => json(200, COUNTED),
    "GET /api/audit?limit=50&outcome=denied&outcome=refused": () => json(200, [auditRow({ id: 7, action: "auth.login", outcome: "denied" })]),
    "GET /api/audit/counts?outcome=denied&outcome=refused": () => json(200, auditCounts({ ...COUNTED, total: 96 })),
    "GET /api/audit?limit=50&outcome=denied&outcome=refused&actor_kind=orchestrator&actor_kind=policy": () => json(200, []),
    "GET /api/audit/counts?outcome=denied&outcome=refused&actor_kind=orchestrator&actor_kind=policy": () =>
      json(200, auditCounts({ ...COUNTED, total: 0 })),
  });
  const { router } = renderWithProviders("/audit");
  await screen.findByRole("table");

  await userEvent.click(screen.getByRole("radio", { name: /^Denied/ }));

  expect(await screen.findByRole("button", { name: "auth.login" })).toBeInTheDocument();
  expect(requested(fetchMock.mock.calls)).toContain("/api/audit?limit=50&outcome=denied&outcome=refused");
  expect(router.state.location.search).toBe("?outcome=denied");

  await userEvent.click(screen.getByRole("checkbox", { name: /^AI/ }));

  expect(await screen.findByText("No entries match these filters")).toBeInTheDocument();
  expect(requested(fetchMock.mock.calls)).toContain(
    "/api/audit?limit=50&outcome=denied&outcome=refused&actor_kind=orchestrator&actor_kind=policy",
  );
  expect(router.state.location.search).toBe("?outcome=denied&actor=ai");

  // Clearing goes back to everything.
  await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(await screen.findByRole("button", { name: "task.create" })).toBeInTheDocument();
  expect(router.state.location.search).toBe("");
});

test("a link with a filter in it opens the log filtered", async () => {
  const fetchMock = routeFetch({
    "GET /api/audit?limit=50&outcome=error&actor_kind=kb": () => json(200, [auditRow({ outcome: "error", actor_kind: "kb", actor_id: "poller", action: "kb.poll" })]),
    "GET /api/audit/counts?outcome=error&actor_kind=kb": () => json(200, COUNTED),
  });
  renderWithProviders("/audit?outcome=errors&actor=kb");

  expect(await screen.findByRole("button", { name: "kb.poll" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: /^Errors/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /^KB/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /^Anyone/ })).not.toBeChecked();
  expect(requested(fetchMock.mock.calls)).toContain("/api/audit?limit=50&outcome=error&actor_kind=kb");
});

test("an empty log says what will fill it", async () => {
  routeFetch({ [LIST]: () => json(200, []), [COUNTS]: () => json(200, auditCounts()) });
  renderWithProviders("/audit");

  expect(await screen.findByText("Nothing has been recorded yet")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
});

test("the log says it is loading with a skeleton, not with words alone", () => {
  routeFetch({
    [LIST]: () => new Promise<Response>(() => undefined),
    [COUNTS]: () => new Promise<Response>(() => undefined),
  });
  renderWithProviders("/audit");

  expect(screen.getByText("Loading the audit log")).toBeInTheDocument();
  expect(document.querySelector('[aria-busy="true"]')).not.toBeNull();
  expect(screen.queryByText("Nothing has been recorded yet")).toBeNull();
});

test("a failed load shows the error in place, with Retry, and no empty sentence", async () => {
  let failing = true;
  routeFetch({
    [LIST]: () => (failing ? json(500, { detail: "database is down" }) : json(200, [auditRow()])),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  expect(await screen.findByRole("alert")).toHaveTextContent("database is down");
  expect(screen.queryByText("Nothing has been recorded yet")).toBeNull();

  failing = false;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByRole("button", { name: "task.create" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("Load older asks for the page before the smallest id and goes away at a short page", async () => {
  // Ids 100..51 (a full page), then 50..49 (short: nothing older).
  const first = Array.from({ length: 50 }, (_, i) => auditRow({ id: 100 - i, action: `action.${100 - i}`, at: at(13, 12) }));
  const fetchMock = routeFetch({
    [LIST]: () => json(200, first),
    "GET /api/audit?limit=50&before_id=51": () =>
      json(200, [auditRow({ id: 50, action: "action.50", at: at(2, 12) }), auditRow({ id: 49, action: "action.49", at: at(1, 12) })]),
    [COUNTS]: () => json(200, auditCounts({ ...COUNTED, total: 52 })),
  });
  renderWithProviders("/audit");
  expect(await screen.findByRole("button", { name: "action.100" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "action.50" })).toBeNull();
  expect(screen.getByText(/Showing/)).toHaveTextContent("Showing 50 of 52 · back to 13 Dec");

  await userEvent.click(screen.getByRole("button", { name: "Load older" }));

  expect(await screen.findByRole("button", { name: "action.49" })).toBeInTheDocument();
  expect(requested(fetchMock.mock.calls)).toContain("/api/audit?limit=50&before_id=51");
  expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();
  expect(screen.getByText(/Showing/)).toHaveTextContent("Showing 52 of 52");
});

test("a failed Load older says so next to the button and keeps the rows", async () => {
  const first = Array.from({ length: 50 }, (_, i) => auditRow({ id: 100 - i, action: `action.${100 - i}` }));
  routeFetch({
    [LIST]: () => json(200, first),
    "GET /api/audit?limit=50&before_id=51": () => json(500, { detail: "database is down" }),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");
  await userEvent.click(await screen.findByRole("button", { name: "Load older" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("database is down");
  expect(screen.getByRole("button", { name: "action.100" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Load older" })).toBeInTheDocument();
});

test("opening an entry shows its full values, each with a Copy; opening another closes it", async () => {
  routeFetch({
    [LIST]: () =>
      json(200, [
        auditRow({
          id: 2,
          action: "task.create",
          target: "t-1049",
          detail: "from=queued to=done",
          payload_digest: "sha256:9f2c4b7e01d3a8c6e5b2f4a9d0c7e1b38a6f5d2c9e0b4a7f1d3c8e6b2a5f9d04",
          at: at(13, 12),
        }),
        auditRow({ id: 1, action: "task.update", target: "t-1050", detail: null, payload_digest: null, at: at(13, 11) }),
      ]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");

  const toggle = await screen.findByRole("button", { name: "task.create" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(toggle);

  expect(toggle).toHaveAttribute("aria-expanded", "true");
  const row = toggle.closest("[role=row]") as HTMLElement;
  expect(within(row).getByText("sha256:9f2c4b7e01d3a8c6e5b2f4a9d0c7e1b38a6f5d2c9e0b4a7f1d3c8e6b2a5f9d04")).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy target" })).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy details" })).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Copy digest" })).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "task.update" }));
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(within(row).queryByRole("button", { name: "Copy target" })).toBeNull();
  // The other entry is the one open now.
  expect(screen.getAllByRole("button", { name: "Copy target" })).toHaveLength(1);
});

test("Copy puts the stored value, not the typed one, on the clipboard", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  routeFetch({
    [LIST]: () => json(200, [auditRow({ action: "task.create", target: "t-1049" })]),
    [COUNTS]: () => json(200, COUNTED),
  });
  renderWithProviders("/audit");
  const user = userEvent.setup();
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });

  await user.click(await screen.findByRole("button", { name: "task.create" }));
  await user.click(screen.getByRole("button", { name: "Copy target" }));

  expect(writeText).toHaveBeenCalledWith("t-1049");
});

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));

  test("entries are cards under short day headings, with the time as an age", async () => {
    routeFetch({
      [LIST]: () =>
        json(200, [
          auditRow({ id: 2, at: new Date(NOW.getTime() - 3 * 60_000).toISOString(), action: "task.create" }),
          auditRow({ id: 1, at: at(12, 12), action: "task.cancel" }),
        ]),
      [COUNTS]: () => json(200, COUNTED),
    });
    renderWithProviders("/audit");

    const today = await screen.findByRole("list", { name: "Today entries" });
    expect(within(today).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("list", { name: "Yesterday entries" })).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    expect(within(today).getByText("3 min")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Today/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Yesterday/ })).toBeInTheDocument();
    expect(screen.getByText(/newest first/)).toHaveTextContent("2 of 4,821 · newest first");
  });

  test("the actor filter is a button that opens a sheet of chips", async () => {
    const fetchMock = routeFetch({
      [LIST]: () => json(200, [auditRow()]),
      [COUNTS]: () => json(200, COUNTED),
      "GET /api/audit?limit=50&actor_kind=machine&actor_kind=agent_conn": () => json(200, [auditRow({ id: 3, action: "agent.connect" })]),
      "GET /api/audit/counts?actor_kind=machine&actor_kind=agent_conn": () => json(200, COUNTED),
    });
    renderWithProviders("/audit");
    await screen.findByRole("button", { name: "task.create" });

    await userEvent.click(screen.getByRole("button", { name: "Actor: anyone" }));
    const sheet = await screen.findByRole("dialog", { name: "Actor" });
    await userEvent.click(within(sheet).getByRole("checkbox", { name: /^Machine/ }));

    expect(await screen.findByRole("button", { name: "Actor: Machine" })).toBeInTheDocument();
    expect(requested(fetchMock.mock.calls)).toContain("/api/audit?limit=50&actor_kind=machine&actor_kind=agent_conn");
  });
});
