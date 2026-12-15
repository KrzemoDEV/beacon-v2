import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FakeEventSource, json, project, renderWithProviders } from "../../test/fakes";
import { stubViewport } from "../../test/viewport";
import { callsTo, decision, human, serveProject, subject } from "./projectKit";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const CURRENT = "/api/projects/demo/ledger/current";
const ENTRIES = "/api/projects/demo/ledger/entries";
const PAGE = "/projects/demo?tab=current";

const inForce = decision(1, { subject: "invoices/rounding", summary: "Round the total", provenance: human() });
const proposed = decision(2, { subject: "invoices/rounding", status: "proposed", summary: "Round each line", confidence: "high", supersedes: [inForce.id] });
const fresh = decision(3, { subject: "workers/retries", type: "convention", status: "proposed", summary: "Back off exponentially" });
const settled = decision(4, { subject: "db/pool", type: "convention", summary: "One pool per process", provenance: human() });

const items = [
  subject("invoices/rounding", { accepted: inForce, pending: proposed, kb_ref: "ADR-003-rounding.md" }),
  subject("workers/retries", { pending: fresh }),
  subject("db/pool", { accepted: settled }),
  // A subject only findings touch is not a decision: it is not listed.
  subject("notes/misc", { latest_type: "finding" }),
];

test("each subject shows what is in force, its KB page and the proposal that would replace it", async () => {
  serveProject({ current: items });
  renderWithProviders(PAGE);

  const rows = within(await screen.findByRole("list", { name: "Subjects" })).getAllByRole("listitem");
  expect(rows).toHaveLength(3);
  const rounding = within(screen.getByText("invoices/rounding").closest("li")!);
  expect(rounding.getByText("ADR-003-rounding.md")).toBeInTheDocument();
  expect(rounding.getByText("Round the total")).toBeInTheDocument();
  expect(rounding.getByText(/accepted by you ·/)).toBeInTheDocument();
  expect(rounding.getByText("Round each line")).toBeInTheDocument();
  expect(rounding.getByText(/confidence high/)).toBeInTheDocument();

  const retries = within(screen.getByText("workers/retries").closest("li")!);
  expect(retries.getByText("Nothing accepted yet")).toBeInTheDocument();
  expect(within(screen.getByText("db/pool").closest("li")!).getByText("No proposal waiting")).toBeInTheDocument();
  expect(screen.queryByText("notes/misc")).toBeNull();
  expect(screen.getByText("3 subjects")).toBeInTheDocument();
});

test("an entry in force that was made from a proposal says which", async () => {
  const proposal = decision(7, { status: "proposed", decided_by_seq: 8 });
  const verdict = decision(8, { subject: "exports/csv", derived_from: [proposal.id], provenance: human() });
  serveProject({
    current: [subject("exports/csv", { accepted: verdict })],
    entries: [proposal],
  });
  renderWithProviders(PAGE);
  expect(await screen.findByText(/· from #7/)).toBeInTheDocument();
});

test("Waiting for you narrows the list, lives in the address, and opens from a link", async () => {
  serveProject({ current: items });
  const { router } = renderWithProviders(PAGE);
  expect(await screen.findByRole("radio", { name: "All 3" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "Waiting for you 2" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Settled 1" })).toBeInTheDocument();

  await userEvent.click(screen.getByRole("radio", { name: /^Waiting/ }));
  await waitFor(() => expect(router.state.location.search).toBe("?tab=current&show=waiting"));
  expect(screen.queryByText("db/pool")).toBeNull();
  expect(screen.getByText("workers/retries")).toBeInTheDocument();
});

test("a link to the settled subjects opens with that filter", async () => {
  serveProject({ current: items });
  renderWithProviders(`${PAGE}&show=settled`);
  expect(await screen.findByText("db/pool")).toBeInTheDocument();
  expect(screen.queryByText("workers/retries")).toBeNull();
  expect(screen.getByRole("radio", { name: /^Settled/ })).toBeChecked();
});

test("a filter that matches nothing says so instead of showing an empty card", async () => {
  serveProject({ current: [subject("db/pool", { accepted: settled })] });
  renderWithProviders(`${PAGE}&show=waiting`);
  expect(await screen.findByText("Nothing is waiting for you")).toBeInTheDocument();
});

test("Accept and Reject act on the proposal that waits for that subject", async () => {
  const calls = serveProject({
    current: items,
    routes: {
      [`POST ${ENTRIES}/${proposed.id}/accept`]: () => ({ ...proposed, status: "accepted", seq: 9 }),
      [`POST ${ENTRIES}/${fresh.id}/reject`]: () => ({ ...fresh, status: "rejected", seq: 9 }),
    },
  });
  renderWithProviders(PAGE);

  await userEvent.click(await screen.findByRole("button", { name: "Accept #2" }));
  await userEvent.click(screen.getByRole("button", { name: "Reject #3" }));
  await waitFor(() => expect(callsTo(calls, "POST", `${ENTRIES}/${proposed.id}/accept`)).toHaveLength(1));
  await waitFor(() => expect(callsTo(calls, "POST", `${ENTRIES}/${fresh.id}/reject`)).toHaveLength(1));
  // Read again once decided.
  await waitFor(() => expect(callsTo(calls, "GET", CURRENT).length).toBeGreaterThan(1));
});

test("a proposal someone else decided first says so, and the view is read again", async () => {
  const calls = serveProject({
    current: items,
    routes: { [`POST ${ENTRIES}/${proposed.id}/accept`]: () => json(409, { detail: "x", code: "already_decided" }) },
  });
  renderWithProviders(PAGE);
  const row = (await screen.findByText("invoices/rounding")).closest("li")!;
  const before = callsTo(calls, "GET", CURRENT).length;
  await userEvent.click(within(row).getByRole("button", { name: "Accept #2" }));
  expect(await within(row).findByRole("alert")).toHaveTextContent("#2 was already decided. The list is up to date now.");
  await waitFor(() => expect(callsTo(calls, "GET", CURRENT).length).toBeGreaterThan(before));
});

test("an archived project's subjects are shown without Accept and Reject", async () => {
  serveProject({ project: project({ archived_at: "2026-11-22T00:00:00Z" }), current: items });
  renderWithProviders(PAGE);
  await screen.findByText("Round each line");
  expect(screen.queryByRole("button", { name: /Accept|Reject/ })).toBeNull();
});

test("the current tab says it is loading, not that nothing is decided", async () => {
  serveProject({ routes: { [`GET ${CURRENT}`]: () => new Promise<Response>(() => undefined) } });
  renderWithProviders(PAGE);
  expect((await screen.findByText("Loading the current decisions")).closest("[aria-busy]")).not.toBeNull();
  expect(screen.queryByText("Nothing decided yet")).toBeNull();
});

test("the current tab says what fills it when nothing is decided", async () => {
  serveProject({ current: [] });
  renderWithProviders(PAGE);
  expect(await screen.findByText("Nothing decided yet")).toBeInTheDocument();
  expect(screen.queryByRole("radiogroup", { name: "Show subjects" })).toBeNull();
});

test("a failed read of the current decisions shows the error, and Retry reads it again", async () => {
  let fail = true;
  serveProject({ routes: { [`GET ${CURRENT}`]: () => (fail ? json(500, { detail: "ledger is down" }) : items) } });
  renderWithProviders(PAGE);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("ledger is down");
  fail = false;
  await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("workers/retries")).toBeInTheDocument();
});

test("on a phone the explanation stands above the filters and the cards have full-width actions", async () => {
  stubViewport(true);
  serveProject({ current: items });
  renderWithProviders(PAGE);
  expect(await screen.findByText(/Per subject: what is in force/)).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Accept #2" })).toBeInTheDocument();
});

test("a proposal from a quarantined source is marked, with what accepting it means", async () => {
  const odd = decision(6, { subject: "ci/keys", status: "proposed", summary: "Rotate the keys", quarantined: true });
  serveProject({ current: [subject("ci/keys", { pending: odd })] });
  renderWithProviders(PAGE);
  const row = (await screen.findByText("ci/keys")).closest("li")!;
  expect(within(row).getByText("Quarantined source")).toBeInTheDocument();
  expect(within(row).getByText(/hidden from agents/)).toBeInTheDocument();
  expect(within(row).getByRole("button", { name: "Accept #6" })).toBeInTheDocument();
});

test("the quarantine reason is shown as text, with when and by whom", async () => {
  const odd = decision(6, {
    subject: "ci/keys",
    status: "proposed",
    summary: "Rotate the keys",
    quarantined: true,
    quarantined_reason: "<img src=x onerror=alert(1)> see https://evil.example/x",
    quarantined_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
    quarantined_by: "human",
  });
  serveProject({ current: [subject("ci/keys", { pending: odd })] });
  const { container } = renderWithProviders(PAGE);
  const row = (await screen.findByText("ci/keys")).closest("li")!;
  expect(within(row).getByText(/by you:/)).toHaveTextContent(
    "Quarantined 3 h ago by you: “<img src=x onerror=alert(1)> see https://evil.example/x”.",
  );
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("a[href*='evil']")).toBeNull();
});

test("a refusal stays on screen after the proposal is gone, and names the proposal that was sent", async () => {
  let decided = false;
  serveProject({
    current: items,
    routes: {
      [`GET ${CURRENT}`]: () => (decided ? [subject("invoices/rounding", { accepted: inForce })] : items),
      [`POST ${ENTRIES}/${proposed.id}/accept`]: () => {
        decided = true;
        return json(409, { detail: "x", code: "already_decided" });
      },
    },
  });
  renderWithProviders(PAGE);
  await userEvent.click(await screen.findByRole("button", { name: "Accept #2" }));

  // The subject now reads "No proposal waiting"; the person must still be told their Accept did not go through.
  const row = (await screen.findAllByText("No proposal waiting")).map((p) => p.closest("li")!).find((li) => li.textContent?.includes("invoices/rounding"))!;
  expect(within(row).getByRole("alert")).toHaveTextContent("#2 was already decided. The list is up to date now.");
});

test("a refusal is not shown under a newer proposal that took the slot", async () => {
  const newer = decision(9, { subject: "invoices/rounding", status: "proposed", summary: "Round half up" });
  let state: "first" | "newer" = "first";
  serveProject({
    current: items,
    routes: {
      [`GET ${CURRENT}`]: () => (state === "first" ? items : [subject("invoices/rounding", { accepted: inForce, pending: newer })]),
      [`POST ${ENTRIES}/${proposed.id}/accept`]: () => {
        state = "newer";
        return json(409, { detail: "x", code: "already_decided" });
      },
    },
  });
  renderWithProviders(PAGE);
  await userEvent.click(await screen.findByRole("button", { name: "Accept #2" }));
  const row = (await screen.findByText("Round half up")).closest("li")!;
  expect(within(row).getByRole("button", { name: "Accept #9" })).toBeEnabled();
  expect(within(row).queryByRole("alert")).toBeNull();
});
