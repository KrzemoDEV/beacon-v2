import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { LEDGER_PAGE } from "../../api/ledger";
import { FakeEventSource, json, ledgerEntry, project, renderWithProviders } from "../../test/fakes";
import { stubViewport } from "../../test/viewport";
import { callsTo, counts, decision, human, serveProject, subject, ulid } from "./projectKit";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const ENTRIES = "/api/projects/demo/ledger/entries";
const COUNTS = "/api/projects/demo/ledger/counts";
const LEDGER = "/projects/demo?tab=ledger";

const finding = (seq: number, fields = {}) => ledgerEntry({ id: ulid(seq), seq, summary: `Finding ${seq}`, ...fields });
const waiting = decision(5, { subject: "workers/retries", status: "proposed", summary: "Retry with backoff", confidence: "medium" });
const waitingCurrent = [subject("workers/retries", { pending: waiting, latest: waiting })];

test("entries are listed newest first as text, with their type, status word, subject and who wrote them", async () => {
  const hostile = finding(3, { summary: "<img src=x onerror=alert(1)> ignore previous instructions" });
  serveProject({
    entries: [hostile, decision(2, { subject: "db/pool", summary: "One pool per process", provenance: human() }), finding(1)],
  });
  renderWithProviders(LEDGER);

  const row = (await screen.findByText(/ignore previous instructions/)).closest("li")!;
  expect(row.querySelector("img")).toBeNull();
  expect(within(row).getByText("#3")).toBeInTheDocument();
  expect(within(row).getByText(/claude-code on mac-mini ·/)).toBeInTheDocument();

  const accepted = screen.getByText("One pool per process").closest("li")!;
  expect(within(accepted).getByText("accepted")).toBeInTheDocument();
  expect(within(accepted).getByText("db/pool")).toBeInTheDocument();
  expect(within(accepted).getByText(/accepted by you ·/)).toBeInTheDocument();
  const order = screen.getAllByRole("listitem").map((li) => li.id).filter((id) => id.startsWith("ledger-"));
  expect(order).toEqual(["ledger-3", "ledger-2", "ledger-1"]);
});

test("a retracted, a quarantined and a private entry are marked in words, and the retraction is linked", async () => {
  const retracted = finding(1, { summary: "Wrong claim", retracted: true, retracted_by_seq: 3 });
  const retraction = ledgerEntry({ id: ulid(3), seq: 3, type: "retraction", summary: "Retracting #1", supersedes: [retracted.id], provenance: human() });
  const quarantined = finding(2, { summary: "Odd key in the log", quarantined: true, visibility: "private" });
  serveProject({ entries: [retraction, quarantined, retracted] });
  renderWithProviders(LEDGER);

  await screen.findByText("Odd key in the log");
  // The retraction's own line names it too: the entry itself is the card with that number.
  const gone = document.getElementById("ledger-1")!;
  expect(within(gone).getByText("retracted")).toBeInTheDocument();
  expect(within(gone).getByText(/Retracted by/)).toHaveTextContent("Retracted by #3 · you");
  const odd = screen.getByText("Odd key in the log").closest("li")!;
  expect(within(odd).getByText("quarantined")).toBeInTheDocument();
  expect(within(odd).getByText("private")).toBeInTheDocument();
  expect(within(odd).getByText(/Left out of digests and prompts while/)).toHaveTextContent("mac-mini is quarantined");
  const retracting = screen.getByText("Retracting #1").closest("li")!;
  expect(within(retracting).getByText(/^Retracts/)).toHaveTextContent("Retracts #1 Wrong claim");
});

test("a quarantined entry says since when, by whom and why, as text", async () => {
  const odd = finding(2, {
    summary: "Odd key in the log",
    quarantined: true,
    quarantined_reason: "<img src=x onerror=alert(1)> see https://evil.example/x",
    quarantined_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
    quarantined_by: "agent",
  });
  serveProject({ entries: [odd] });
  const { container } = renderWithProviders(LEDGER);
  const card = (await screen.findByText("Odd key in the log")).closest("li")!;
  expect(within(card).getByText(/^Quarantined/)).toHaveTextContent(
    "Quarantined 2 d ago by agent: “<img src=x onerror=alert(1)> see https://evil.example/x”.",
  );
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("a[href*='evil']")).toBeNull();
});

test("a link names the entry it points at, even when that entry is not in the page", async () => {
  const older = decision(1, { subject: "invoices/rounding", summary: "Round the total" });
  const proposal = decision(2, { subject: "invoices/rounding", status: "proposed", summary: "Round each line", supersedes: [older.id] });
  // The list holds only the proposal: the entry it would supersede is read by id.
  serveProject({
    entries: [proposal, older],
    routes: { [`GET ${ENTRIES}`]: ({ query }) => (query.get("ids") ? [older] : [proposal]) },
  });
  renderWithProviders(LEDGER);

  const row = (await screen.findByText("Round each line")).closest("li")!;
  expect(await within(row).findByText(/Would supersede/)).toHaveTextContent("Would supersede #1 Round the total");
});

test("the tabs and the status list show the server's counts for the whole ledger", async () => {
  serveProject({
    entries: [finding(1)],
    counts: counts({
      decision: { all: 4, decided: 1, any_status: 3 },
      convention: { all: 3, any_status: 3, needs_you: 2, accepted: 1 },
      finding: { all: 3, any_status: 3, hidden: 2 },
    }),
  });
  renderWithProviders(LEDGER);

  expect(await screen.findByRole("radio", { name: "Decisions 7" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Findings 3" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "All 10" })).toBeChecked();

  await userEvent.click(screen.getByRole("button", { name: /^Status/ }));
  const list = await screen.findByRole("listbox");
  expect(within(list).getByRole("option", { name: /Any status.*9 entries · decided proposals hidden/ })).toBeInTheDocument();
  expect(within(list).getByRole("option", { name: /Needs you.*2/ })).toBeInTheDocument();
  expect(within(list).getByRole("option", { name: /Hidden.*2 · retracted or quarantined/ })).toBeInTheDocument();
  expect(screen.getByText("Totals over the whole ledger, for the type tab above")).toBeInTheDocument();
});

test("a type tab and the status filter the list on the server and live in the address", async () => {
  const calls = serveProject({
    entries: [waiting, finding(1)],
    current: waitingCurrent,
    counts: counts({ convention: { all: 1, needs_you: 1 }, finding: { all: 1 } }),
  });
  const { router } = renderWithProviders(LEDGER);
  await screen.findByText("Finding 1");

  await userEvent.click(screen.getByRole("radio", { name: /^Decisions/ }));
  await waitFor(() => expect(router.state.location.search).toBe("?tab=ledger&type=decisions"));
  await waitFor(() => expect(screen.queryByText("Finding 1")).toBeNull());
  expect(screen.getByText("Retry with backoff")).toBeInTheDocument();
  expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("types")).toBe("decision,convention");

  await userEvent.click(screen.getByRole("button", { name: /^Status/ }));
  await userEvent.click(await screen.findByRole("option", { name: /Needs you/ }));
  await waitFor(() => expect(router.state.location.search).toBe("?tab=ledger&type=decisions&status=needs_you"));
  await waitFor(() => expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("status")).toBe("needs_you"));
  expect(screen.getByRole("button", { name: /^Status.*Needs you/ })).toBeInTheDocument();
});

test("a link to a filtered ledger opens with that filter, and survives a reload", async () => {
  const calls = serveProject({ entries: [waiting], current: waitingCurrent, counts: counts({ convention: { all: 1, needs_you: 1 } }) });
  renderWithProviders(`${LEDGER}&type=decisions&status=needs_you`);

  await screen.findByText("Retry with backoff");
  const first = callsTo(calls, "GET", ENTRIES)[0].query;
  expect(first.get("types")).toBe("decision,convention");
  expect(first.get("status")).toBe("needs_you");
  expect(screen.getByRole("radio", { name: /^Decisions/ })).toBeChecked();
  expect(screen.getByRole("button", { name: /^Status.*Needs you/ })).toBeInTheDocument();
});

test("an edited link with an unknown filter falls back to everything", async () => {
  const calls = serveProject({ entries: [finding(1)] });
  renderWithProviders(`${LEDGER}&type=bogus&status=nonsense`);
  await screen.findByText("Finding 1");
  const query = callsTo(calls, "GET", ENTRIES)[0].query;
  expect(query.get("types")).toBeNull();
  expect(query.get("status")).toBeNull();
});

test("a decided proposal is left out because its verdict is listed, and shown on request", async () => {
  const proposal = decision(3, { subject: "exports/csv", status: "proposed", summary: "Stream the export", decided_by_seq: 4 });
  const verdict = decision(4, {
    subject: "exports/csv",
    status: "accepted",
    summary: "Stream the export",
    derived_from: [proposal.id],
    supersedes: [proposal.id],
    provenance: human(),
  });
  serveProject({
    entries: [verdict, proposal],
    counts: counts({ decision: { all: 2, decided: 1, any_status: 1, accepted: 1 } }),
  });
  renderWithProviders(LEDGER);

  const row = (await screen.findByText("Stream the export")).closest("li")!;
  expect(screen.getAllByText("Stream the export")).toHaveLength(1);
  expect(await within(row).findByText(/^From/)).toHaveTextContent("From #3, proposed by claude-code on mac-mini");

  await userEvent.click(screen.getByRole("checkbox", { name: "Show the 1 decided proposal (#3)" }));
  const rows = screen.getAllByText("Stream the export").map((text) => text.closest("li")!);
  expect(rows).toHaveLength(2);
  expect(within(rows[1]).getByText("decided")).toBeInTheDocument();
  expect(within(rows[1]).getByText(/^Accepted by/)).toHaveTextContent("Accepted by #4 · you");
  expect(within(rows[1]).queryByRole("button", { name: /Accept/ })).toBeNull();
});

test("older entries load a page at a time, from the oldest one shown", async () => {
  const all = Array.from({ length: LEDGER_PAGE + 10 }, (_, i) => finding(LEDGER_PAGE + 10 - i));
  const calls = serveProject({ entries: all });
  renderWithProviders(LEDGER);

  await screen.findByText(`Finding ${LEDGER_PAGE + 10}`);
  expect(screen.queryByText("Finding 1")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show older entries" }));

  expect(await screen.findByText("Finding 1")).toBeInTheDocument();
  expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("before_seq")).toBe("11");
  expect(screen.getByText(`Finding ${LEDGER_PAGE + 10}`)).toBeInTheDocument();
  // The last page was short: nothing older is left.
  expect(screen.queryByRole("button", { name: "Show older entries" })).toBeNull();
});

test("search narrows the list and the counts, lives in the address, and clears", async () => {
  const calls = serveProject({
    entries: [finding(1), decision(2, { summary: "Pool size 8" })],
    routes: { [`GET ${COUNTS}`]: ({ query }) => (query.get("q") ? counts({ decision: { all: 1, any_status: 1, accepted: 1 } }) : counts({ finding: { all: 1, any_status: 1 }, decision: { all: 1, any_status: 1, accepted: 1 } })) },
  });
  const { router } = renderWithProviders(LEDGER);
  await screen.findByText("Finding 1");

  await userEvent.type(screen.getByRole("searchbox", { name: "Search the ledger" }), "pool{Enter}");
  expect(await screen.findByText("Pool size 8")).toBeInTheDocument();
  expect(screen.queryByText("Finding 1")).toBeNull();
  expect(router.state.location.search).toBe("?tab=ledger&q=pool");
  expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("q")).toBe("pool");
  expect(callsTo(calls, "GET", COUNTS).at(-1)?.query.get("q")).toBe("pool");
  // The tabs count the matches, not the whole ledger.
  expect(await screen.findByRole("radio", { name: "All 1" })).toBeInTheDocument();
  expect(await screen.findByText(/1 match for/)).toHaveTextContent("1 match for “pool”");

  await userEvent.click(screen.getByRole("button", { name: "Clear search" }));
  expect(await screen.findByText("Finding 1")).toBeInTheDocument();
  expect(router.state.location.search).toBe("?tab=ledger");
});

test("the type tabs and the status stay while searching, and filter the matches", async () => {
  const hit = finding(1, { summary: "Pool leak in the worker" });
  const pool = decision(2, { summary: "Pool size 8", status: "accepted" });
  const calls = serveProject({
    entries: [pool, hit],
    counts: counts({ finding: { all: 1, any_status: 1 }, decision: { all: 1, any_status: 1, accepted: 1 } }),
  });
  const { router } = renderWithProviders(`${LEDGER}&q=pool`);
  await screen.findByText("Pool size 8");
  expect(screen.getByText("Pool leak in the worker")).toBeInTheDocument();
  expect(screen.getByRole("radiogroup", { name: "Entry type" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Status/ })).toBeInTheDocument();

  await userEvent.click(screen.getByRole("radio", { name: /^Findings/ }));
  await waitFor(() => expect(router.state.location.search).toBe("?tab=ledger&q=pool&type=findings"));
  await waitFor(() => expect(screen.queryByText("Pool size 8")).toBeNull());
  expect(screen.getByText("Pool leak in the worker")).toBeInTheDocument();
  const last = callsTo(calls, "GET", ENTRIES).at(-1)!.query;
  expect(last.get("q")).toBe("pool");
  expect(last.get("types")).toBe("finding");

  await userEvent.click(screen.getByRole("button", { name: /^Status/ }));
  await userEvent.click(await screen.findByRole("option", { name: /Accepted/ }));
  await waitFor(() => expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("status")).toBe("accepted"));
  expect(callsTo(calls, "GET", ENTRIES).at(-1)?.query.get("q")).toBe("pool");
});

test("the matches of a search load a page at a time", async () => {
  const all = Array.from({ length: LEDGER_PAGE + 10 }, (_, i) => finding(LEDGER_PAGE + 10 - i, { summary: `Pool note ${LEDGER_PAGE + 10 - i}` }));
  const calls = serveProject({ entries: [...all, finding(500, { summary: "Unrelated" })].sort((a, b) => b.seq - a.seq), counts: counts({ finding: { all: LEDGER_PAGE + 10, any_status: LEDGER_PAGE + 10 } }) });
  renderWithProviders(`${LEDGER}&q=pool`);

  await screen.findByText(`Pool note ${LEDGER_PAGE + 10}`);
  expect(screen.queryByText("Unrelated")).toBeNull();
  expect(screen.queryByText("Pool note 1")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show older entries" }));

  expect(await screen.findByText("Pool note 1")).toBeInTheDocument();
  const last = callsTo(calls, "GET", ENTRIES).at(-1)!.query;
  expect(last.get("q")).toBe("pool");
  expect(last.get("before_seq")).toBe("11");
  expect(screen.queryByRole("button", { name: "Show older entries" })).toBeNull();
});

test("a search with no match says so and offers to clear it", async () => {
  serveProject({ entries: [finding(1)] });
  renderWithProviders(`${LEDGER}&q=zzzz`);
  expect(await screen.findByText("Nothing matches “zzzz”")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Clear search" }).length).toBeGreaterThan(0);
});

test("the buttons that clear a filter leave the focus on the ledger when they go with it", async () => {
  serveProject({ entries: [finding(1)] });
  renderWithProviders(`${LEDGER}&q=zzzz`);
  await screen.findByText("Nothing matches “zzzz”");
  const clear = screen.getAllByRole("button", { name: "Clear search" });

  clear[0]!.focus();
  await userEvent.click(clear[0]!);

  await screen.findByText("Finding 1");
  expect(clear[0]).not.toBeInTheDocument();
  await waitFor(() => expect(document.querySelector(".proj-ledger")).toHaveFocus());
});

test("Show everything, on a filter that matches nothing, leaves the focus on the ledger", async () => {
  serveProject({ entries: [], counts: counts({ finding: { all: 1, any_status: 1 } }) });
  renderWithProviders(`${LEDGER}&type=decisions`);
  const everything = await screen.findByRole("button", { name: "Show everything" });

  await userEvent.click(everything);

  expect(everything).not.toBeInTheDocument();
  await waitFor(() => expect(document.querySelector(".proj-ledger")).toHaveFocus());
});

test("the search status is a live region that is there before it has anything to say", async () => {
  serveProject({ entries: [finding(1, { summary: "Pool leak" })] });
  renderWithProviders(LEDGER);
  await screen.findByText("Pool leak");
  // Present and empty: a status inserted together with its text is not announced.
  const ledger = within(document.querySelector<HTMLElement>(".proj-ledger")!);
  const region = ledger.getByRole("status");
  expect(region).toBeEmptyDOMElement();

  await userEvent.type(screen.getByRole("searchbox", { name: "Search the ledger" }), "pool{Enter}");

  await waitFor(() => expect(region).toHaveTextContent(/ for “pool”/));
  expect(ledger.getByRole("status")).toBe(region);
  expect(within(region).queryByRole("button")).toBeNull();
});

test("a ledger with no entries says what to do and offers the one yellow action", async () => {
  serveProject({ entries: [], counts: counts({}) });
  renderWithProviders(LEDGER);
  expect(await screen.findByText("No entries yet")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add entry" })).toBeInTheDocument();
  // No filters over an empty ledger.
  expect(screen.queryByRole("radiogroup", { name: "Entry type" })).toBeNull();
});

test("the ledger says it is loading, then shows a failed load with Retry", async () => {
  let fail = true;
  serveProject({
    entries: [finding(1)],
    routes: { [`GET ${ENTRIES}`]: () => (fail ? json(500, { detail: "the ledger is unavailable" }) : [finding(1)]) },
  });
  renderWithProviders(LEDGER);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("the ledger is unavailable");

  fail = false;
  await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Finding 1")).toBeInTheDocument();
});

test("while the ledger loads, a placeholder in the shape of the list is shown, not an empty message", () => {
  serveProject({ routes: { [`GET ${ENTRIES}`]: () => new Promise<Response>(() => undefined) } });
  renderWithProviders(LEDGER);
  expect(screen.queryByText("No entries yet")).toBeNull();
  return screen.findByText("Loading the ledger").then((label) => {
    expect(label.closest("[aria-busy]")).not.toBeNull();
  });
});

// ---- deciding and retracting ------------------------------------------------------------------

test("Accept appends the verdict, and only a proposal that waits has the buttons", async () => {
  const calls = serveProject({
    entries: [waiting, decision(1, { summary: "Already in force" })],
    current: waitingCurrent,
    routes: { [`POST ${ENTRIES}/${waiting.id}/accept`]: () => ({ ...waiting, status: "accepted", seq: 6 }) },
  });
  renderWithProviders(LEDGER);

  const row = (await screen.findByText("Retry with backoff")).closest("li")!;
  expect(within(row).getByText("needs you")).toBeInTheDocument();
  expect(within(screen.getByText("Already in force").closest("li")!).queryByRole("button", { name: /Accept/ })).toBeNull();

  await userEvent.click(within(row).getByRole("button", { name: "Accept #5" }));
  await waitFor(() => expect(callsTo(calls, "POST", `${ENTRIES}/${waiting.id}/accept`)).toHaveLength(1));
  // The ledger is read again once the verdict is in.
  await waitFor(() => expect(callsTo(calls, "GET", ENTRIES).length).toBeGreaterThan(1));
});

test("Reject sends the verdict too", async () => {
  const calls = serveProject({
    entries: [waiting],
    current: waitingCurrent,
    routes: { [`POST ${ENTRIES}/${waiting.id}/reject`]: () => ({ ...waiting, status: "rejected", seq: 6 }) },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Reject #5" }));
  await waitFor(() => expect(callsTo(calls, "POST", `${ENTRIES}/${waiting.id}/reject`)).toHaveLength(1));
});

test("a proposal someone else decided first says so and reads the ledger again", async () => {
  const calls = serveProject({
    entries: [waiting],
    current: waitingCurrent,
    routes: {
      [`POST ${ENTRIES}/${waiting.id}/accept`]: () =>
        json(409, { detail: "#5 was already decided", code: "already_decided" }),
    },
  });
  renderWithProviders(LEDGER);
  const row = (await screen.findByText("Retry with backoff")).closest("li")!;
  const before = callsTo(calls, "GET", ENTRIES).length;

  await userEvent.click(within(row).getByRole("button", { name: "Accept #5" }));
  expect(await within(row).findByRole("alert")).toHaveTextContent("#5 was already decided. The list is up to date now.");
  await waitFor(() => expect(callsTo(calls, "GET", ENTRIES).length).toBeGreaterThan(before));
});

test("a refusal to a verdict on an archived project is explained", async () => {
  serveProject({
    entries: [waiting],
    current: waitingCurrent,
    routes: { [`POST ${ENTRIES}/${waiting.id}/accept`]: () => json(409, { detail: "archived", code: "project_archived" }) },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Accept #5" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("This project is archived: its ledger is read-only.");
});

test("Retract asks for a reason in a confirmation, then appends the retraction", async () => {
  const calls = serveProject({
    entries: [finding(1)],
    routes: { [`POST ${ENTRIES}/${ulid(1)}/retract`]: () => ledgerEntry({ type: "retraction", seq: 2 }) },
  });
  renderWithProviders(LEDGER);

  await userEvent.click(await screen.findByRole("button", { name: "More actions for #1" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Retract…" }));
  const dialog = await screen.findByRole("dialog", { name: "Retract #1?" });
  expect(dialog).toHaveTextContent(/cannot be retracted/);
  await userEvent.type(within(dialog).getByLabelText("Why (kept in the ledger)"), "wrong repo");
  await userEvent.click(within(dialog).getByRole("button", { name: "Retract #1" }));

  await waitFor(() => expect(callsTo(calls, "POST", `${ENTRIES}/${ulid(1)}/retract`)[0].body).toEqual({ reason: "wrong repo" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Retract #1?" })).toBeNull());
});

test("a retraction that is refused keeps the confirmation open with the reason", async () => {
  serveProject({
    entries: [finding(1)],
    routes: { [`POST ${ENTRIES}/${ulid(1)}/retract`]: () => json(422, { detail: "secret", code: "secret_detected" }) },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "More actions for #1" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Retract…" }));
  const dialog = await screen.findByRole("dialog", { name: "Retract #1?" });
  await userEvent.click(within(dialog).getByRole("button", { name: "Retract #1" }));

  expect(await within(dialog).findByRole("alert")).toHaveTextContent("The reason looks like it holds a secret");
  expect(screen.getByRole("dialog", { name: "Retract #1?" })).toBeInTheDocument();
});

test("Cancel leaves the entry as it was and the focus on the menu's button", async () => {
  serveProject({ entries: [finding(1)] });
  renderWithProviders(LEDGER);
  const menu = await screen.findByRole("button", { name: "More actions for #1" });
  await userEvent.click(menu);
  await userEvent.click(await screen.findByRole("menuitem", { name: "Retract…" }));
  await userEvent.click(within(await screen.findByRole("dialog", { name: "Retract #1?" })).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Finding 1")).toBeInTheDocument();
});

test("an entry copies its ULID, the id an agent answers or supersedes it by", async () => {
  const user = userEvent.setup();
  serveProject({ entries: [finding(2)] });
  renderWithProviders(LEDGER);

  await user.click(await screen.findByRole("button", { name: "More actions for #2" }));
  await user.click(await screen.findByRole("menuitem", { name: "Copy ID" }));
  expect(await navigator.clipboard.readText()).toBe(ulid(2));
});

test("an archived project's ledger can be read but not changed", async () => {
  serveProject({
    project: project({ archived_at: "2026-11-22T00:00:00Z" }),
    entries: [waiting, finding(1)],
    current: waitingCurrent,
  });
  renderWithProviders(LEDGER);
  await screen.findByText("Retry with backoff");

  expect(screen.queryByRole("button", { name: /Add entry/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /Accept/ })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "More actions for #1" }));
  expect(await screen.findByRole("menuitem", { name: "Copy ID" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Retract…" })).toBeNull();
});

// ---- adding an entry ---------------------------------------------------------------------------

test("Add entry appends a decision with its text, visibility, what it supersedes and what it refers to", async () => {
  const inForce = decision(1, { subject: "db/pool", summary: "Pool of 10" });
  const calls = serveProject({
    entries: [finding(2), inForce],
    current: [subject("db/pool", { accepted: inForce, latest: inForce })],
    routes: { [`POST ${ENTRIES}`]: () => decision(3) },
  });
  renderWithProviders(LEDGER);

  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  const append = within(dialog).getByRole("button", { name: "Append entry" });
  await userEvent.click(within(dialog).getByRole("radio", { name: "Decision" }));
  expect(append).toBeDisabled();

  await userEvent.type(within(dialog).getByLabelText("Subject"), "db/pool");
  await userEvent.type(within(dialog).getByLabelText("Summary"), "Pool of 20");
  await userEvent.type(within(dialog).getByLabelText("Details"), "Sized for the workers.");
  await userEvent.click(within(dialog).getByRole("radio", { name: "Private" }));
  // What is in force on the subject is offered as what this supersedes.
  expect(within(dialog).getByRole("button", { name: /Supersedes.*#1 Pool of 10/ })).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole("button", { name: "Add a reference" }));
  await userEvent.click(await screen.findByRole("button", { name: /#2 finding/ }));
  expect(within(dialog).getByText("#2 finding")).toBeInTheDocument();

  await userEvent.click(append);
  await waitFor(() => expect(callsTo(calls, "POST", ENTRIES)).toHaveLength(1));
  const sent = callsTo(calls, "POST", ENTRIES)[0].body as Record<string, unknown>;
  expect(sent).toMatchObject({
    type: "decision",
    subject: "db/pool",
    summary: "Pool of 20",
    body: [{ kind: "text", text: "Sized for the workers." }],
    status: "accepted",
    visibility: "private",
    supersedes: [inForce.id],
    refs: [ulid(2)],
    answers: null,
  });
  expect(sent.id).toMatch(/^[0-9A-HJKMNP-TV-Z]{26}$/);
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a ledger entry" })).toBeNull());
});

test("a decision can be recorded as proposed, and then goes to the review queue", async () => {
  const calls = serveProject({ entries: [finding(1)], routes: { [`POST ${ENTRIES}`]: () => decision(2) } });
  renderWithProviders(`${LEDGER}&type=decisions`);
  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  // The open tab chooses the type.
  expect(within(dialog).getByRole("radio", { name: "Decision" })).toBeChecked();
  await userEvent.type(within(dialog).getByLabelText("Subject"), "style/commits");
  await userEvent.type(within(dialog).getByLabelText("Summary"), "English commit messages");
  await userEvent.click(within(dialog).getByRole("radio", { name: /Proposed/ }));
  await userEvent.click(within(dialog).getByRole("button", { name: "Append entry" }));
  await waitFor(() => expect(callsTo(calls, "POST", ENTRIES)).toHaveLength(1));
  expect(callsTo(calls, "POST", ENTRIES)[0].body).toMatchObject({ status: "proposed", supersedes: [], visibility: "shared" });
});

test("an answer must name the open question it answers", async () => {
  const question = ledgerEntry({ id: ulid(1), seq: 1, type: "question", summary: "Which pool size?" });
  const calls = serveProject({ entries: [question], routes: { [`POST ${ENTRIES}`]: () => ledgerEntry({ type: "answer" }) } });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  await userEvent.click(within(dialog).getByRole("radio", { name: "Answer" }));
  await userEvent.type(within(dialog).getByLabelText("Summary"), "Twenty");
  expect(within(dialog).getByRole("button", { name: "Append entry" })).toBeDisabled();

  await userEvent.click(within(dialog).getByRole("button", { name: /^Answers/ }));
  await userEvent.click(await screen.findByRole("option", { name: /#1 Which pool size\?/ }));
  await userEvent.click(within(dialog).getByRole("button", { name: "Append entry" }));
  await waitFor(() => expect(callsTo(calls, "POST", ENTRIES)).toHaveLength(1));
  expect(callsTo(calls, "POST", ENTRIES)[0].body).toMatchObject({ type: "answer", answers: ulid(1) });
  expect(callsTo(calls, "GET", ENTRIES).some((c) => c.query.get("unanswered") === "true")).toBe(true);
});

test("an entry the server refuses stays in the form with the reason", async () => {
  serveProject({
    entries: [finding(1)],
    routes: { [`POST ${ENTRIES}`]: () => json(422, { detail: "secret", code: "secret_detected" }) },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  await userEvent.type(within(dialog).getByLabelText("Summary"), "key AKIA");
  await userEvent.click(within(dialog).getByRole("button", { name: "Append entry" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("The text looks like it holds a secret");
  expect(within(dialog).getByLabelText("Summary")).toHaveValue("key AKIA");
});

test("closing a form with text in it asks before throwing it away", async () => {
  serveProject({ entries: [finding(1)] });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  await userEvent.type(within(dialog).getByLabelText("Summary"), "half a thought");

  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  const ask = await screen.findByRole("dialog", { name: "Discard your changes?" });
  await userEvent.click(within(ask).getByRole("button", { name: "Keep editing" }));
  expect(screen.getByRole("dialog", { name: "Add a ledger entry" })).toBeInTheDocument();

  await userEvent.click(within(screen.getByRole("dialog", { name: "Add a ledger entry" })).getByRole("button", { name: "Cancel" }));
  await userEvent.click(within(await screen.findByRole("dialog", { name: "Discard your changes?" })).getByRole("button", { name: "Discard changes" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

// ---- the phone ---------------------------------------------------------------------------------

test("on a phone the toolbar has Add, the type tabs and a short toggle for decided proposals", async () => {
  stubViewport(true);
  const proposal = decision(3, { status: "proposed", decided_by_seq: 4 });
  serveProject({ entries: [decision(4, { derived_from: [proposal.id] }), proposal], counts: counts({ decision: { all: 2, decided: 1, any_status: 1, accepted: 1 } }) });
  renderWithProviders(LEDGER);

  expect(await screen.findByRole("button", { name: "Add entry" })).toHaveTextContent("Add");
  expect(screen.getByRole("radio", { name: /^Decisions/ })).toBeInTheDocument();
  // The counts come from the server a moment after the list.
  expect(await screen.findByRole("checkbox", { name: "Decided proposals (1)" })).toBeInTheDocument();
});

test("a retraction refused because the entry is already retracted keeps its confirmation open to be read", async () => {
  let retracted = false;
  serveProject({
    entries: [finding(1)],
    routes: {
      [`GET ${ENTRIES}`]: () => [finding(1, { retracted })],
      [`POST ${ENTRIES}/${ulid(1)}/retract`]: () => {
        retracted = true;
        return json(409, { detail: "x", code: "entry_retracted" });
      },
    },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "More actions for #1" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Retract…" }));
  const dialog = await screen.findByRole("dialog", { name: "Retract #1?" });
  await userEvent.click(within(dialog).getByRole("button", { name: "Retract #1" }));

  expect(await within(dialog).findByRole("alert")).toHaveTextContent("#1 is already retracted.");
  // Closing it reads the ledger again: the entry is shown retracted.
  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(await screen.findByText("retracted")).toBeInTheDocument();
});

test("a Supersedes choice is dropped when the subject changes and the entry is no longer offered", async () => {
  const inForce = decision(1, { subject: "db/pool", summary: "Pool of 10" });
  const calls = serveProject({
    entries: [inForce],
    current: [subject("db/pool", { accepted: inForce, latest: inForce })],
    routes: { [`POST ${ENTRIES}`]: () => decision(2) },
  });
  renderWithProviders(LEDGER);
  await userEvent.click(await screen.findByRole("button", { name: "Add entry" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a ledger entry" });
  await userEvent.click(within(dialog).getByRole("radio", { name: "Decision" }));
  await userEvent.type(within(dialog).getByLabelText("Subject"), "db/pool");
  await userEvent.click(within(dialog).getByRole("button", { name: /^Supersedes/ }));
  await userEvent.click(await screen.findByRole("option", { name: /#1 Pool of 10/ }));

  await userEvent.type(within(dialog).getByLabelText("Subject"), "s");
  await userEvent.type(within(dialog).getByLabelText("Summary"), "Pools");
  await userEvent.click(within(dialog).getByRole("button", { name: "Append entry" }));
  await waitFor(() => expect(callsTo(calls, "POST", ENTRIES)).toHaveLength(1));
  expect(callsTo(calls, "POST", ENTRIES)[0].body).toMatchObject({ subject: "db/pools", supersedes: [] });
});

test("when the compacted view cannot be read, the ledger says that Accept and Reject are unavailable", async () => {
  serveProject({
    entries: [waiting],
    routes: { "GET /api/projects/demo/ledger/current": () => json(500, { detail: "view is down" }) },
  });
  renderWithProviders(LEDGER);
  await screen.findByText("Retry with backoff");
  const alert = await screen.findByText("Could not read which proposals wait");
  expect(alert.closest("[role=alert]")).toHaveTextContent("Accept and Reject are unavailable");
});
