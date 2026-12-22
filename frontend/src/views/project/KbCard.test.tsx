import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { AdrRequest, KbWrite, ProjectKb } from "../../api/kb";
import {
  FakeEventSource,
  json,
  kbStatus,
  project,
  renderWithProviders,
  routeFetch,
} from "../../test/fakes";
import { stubViewport } from "../../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const KB = "GET /api/projects/demo/kb";
const base = {
  "GET /api/projects/demo": () => json(200, project({ kb_path: "projects/demo" })),
  "GET /api/sessions?project=demo": () => json(200, []),
  "GET /api/sessions": () => json(200, []),
  "GET /api/ledger/health": () => json(200, { pending_reviews: 0, default_partition_rows: 0 }),
};

function owned(overrides: Partial<KbWrite> = {}): KbWrite {
  return {
    id: 1,
    path: "projects/demo/80-Agents/digest",
    kind: "digest",
    day: null,
    state: "ok",
    written_at: new Date(Date.now() - 12 * 60_000).toISOString(),
    conflict_at: null,
    conflict_reason: null,
    private_left_out: 0,
    state_changed_at: null,
    edited_at: null,
    last_error: null,
    withheld_count: 0,
    ...overrides,
  };
}

function card(overrides: Partial<ProjectKb> = {}): ProjectKb {
  return {
    kb_path: "projects/demo",
    enabled: true,
    writes_enabled: true,
    browse_url: "https://kb.example",
    last_poll_at: new Date(Date.now() - 6 * 60_000).toISOString(),
    adrs: [
      {
        path: "projects/demo/30-Decisions/ADR-002-pool-size",
        title: "ADR-002: Pool size",
        adr_number: 2,
        status: "accepted",
      },
    ],
    canonical: [{ path: "projects/demo/index", title: "Demo", adr_number: null, status: null }],
    owned: [owned()],
    owned_total: 1,
    adr_requests: [],
    ...overrides,
  };
}

const conflict = (overrides: Partial<KbWrite> = {}) =>
  owned({
    id: 2,
    kind: "daily",
    day: "2026-12-12",
    path: "projects/demo/80-Agents/daily/2026-12-12",
    state: "conflict",
    conflict_reason: "edited",
    edited_at: new Date(Date.now() - 3 * 3600_000).toISOString(),
    written_at: new Date(Date.now() - 20 * 3600_000).toISOString(),
    ...overrides,
  });

const resolveButton = () => screen.findByRole("button", { name: /^Resolve .*2026-12-12/ });

function adrRequest(overrides: Partial<AdrRequest> = {}): AdrRequest {
  return {
    id: 7,
    ledger_seq: 4,
    entry_id: "01JD",
    subject: "db/engine",
    state: "failed",
    attempts: 5,
    adr_number: null,
    kb_ref: null,
    generator: null,
    error: "the KB could not be reached",
    created_at: "2026-11-28T10:00:00Z",
    done_at: null,
    ...overrides,
  };
}

describe("states of the tab", () => {
  test("while the link is read the tab is a busy skeleton, not the word Loading", async () => {
    routeFetch({ ...base, [KB]: () => new Promise<Response>(() => {}) });
    renderWithProviders("/projects/demo?tab=kb");
    const busy = await screen.findByText("Loading the KB link");
    expect(busy.closest("[aria-busy='true']")).not.toBeNull();
  });

  test("a failed read says what failed and Retry reads it again", async () => {
    let answer = 502;
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => (answer === 502 ? json(502, { detail: "the KB could not be listed" }) : json(200, card())),
    });
    renderWithProviders("/projects/demo?tab=kb");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load the KB link");
    expect(alert).toHaveTextContent("the KB could not be listed");

    answer = 200;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Knowledge base")).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/demo/kb"))).toHaveLength(2);
  });

  test("with the integration off the tab names the variable and offers it to copy", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(200, card({ enabled: false, writes_enabled: false, kb_path: null, owned: [], adrs: [], canonical: [] })),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByRole("heading", { name: "The KB integration is off" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Copy variable name/ })).toBeInTheDocument();
    expect(screen.getByText("What you get with a KB")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Link a KB folder" })).not.toBeInTheDocument();
  });

  test("a phone opens with a line saying how many pages need you", async () => {
    stubViewport(true);
    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            owned: [owned(), conflict(), owned({ id: 3, state: "error", last_error: "KB answered 503" })],
            owned_total: 3,
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByText("1 page in conflict, 1 failed write")).toBeInTheDocument();
    // The connection is the last card on a phone, not the first.
    const regions = screen.getAllByRole("region").map((region) => region.getAttribute("aria-labelledby"));
    expect(regions.length).toBeGreaterThan(3);
    const last = screen.getAllByRole("region").at(-1) as HTMLElement;
    expect(within(last).getByText("Knowledge base")).toBeInTheDocument();
  });
});

describe("Beacon's pages", () => {
  test("each page shows its state as a lamp and a word and what happened to it", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            owned: [
              owned({ private_left_out: 1 }),
              conflict(),
              owned({ id: 3, kind: "daily", day: "2026-12-11", path: "projects/demo/80-Agents/daily/2026-12-11", state: "error", written_at: null, last_error: "KB answered 503" }),
              owned({ id: 4, kind: "daily", day: "2026-12-10", path: "projects/demo/80-Agents/daily/2026-12-10", state: "detached", state_changed_at: new Date(Date.now() - 3 * 86400_000).toISOString() }),
            ],
            owned_total: 9,
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=kb");
    const ok = await screen.findByRole("listitem", { name: "projects/demo/80-Agents/digest, ok" });
    expect(within(ok).getByText("Written 12 min ago · 1 private entry withheld")).toBeInTheDocument();
    const stuck = screen.getByRole("listitem", { name: /2026-12-12, conflict/ });
    expect(within(stuck).getByText("DAILY · 12 DEC")).toBeInTheDocument();
    expect(within(stuck).getByText(/Edited by someone else 3 h ago, after Beacon wrote it 20 h ago/)).toBeInTheDocument();
    expect(within(screen.getByRole("listitem", { name: /2026-12-11, error/ })).getByText("KB answered 503 · never written")).toBeInTheDocument();
    expect(screen.getByText("Left to its editor 3 d ago; Beacon does not write it")).toBeInTheDocument();
    // Only some of the nine pages are listed: the card says so.
    expect(screen.getByText(/Showing 4 of 9 pages/)).toBeInTheDocument();
  });

  test("a conflict opens Resolve…; Overwrite is confirmed there and the row gets the focus back", async () => {
    let state = "conflict";
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card({ owned: [owned(), conflict({ state, conflict_reason: state === "ok" ? null : "edited" })] })),
      "POST /api/kb/writes/2/resolve": () => {
        state = "ok";
        return json(200, conflict({ state: "ok" }));
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await resolveButton());
    const dialog = await screen.findByRole("dialog", { name: "Resolve the conflict" });
    expect(within(dialog).getByText(/Replaces their edit with Beacon's version/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/kb/writes/2/resolve", expect.anything());

    await userEvent.click(within(dialog).getByRole("button", { name: "Overwrite" }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/kb/writes/2/resolve",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ action: "overwrite" }) }),
    );
    // The button that was pressed is gone with the conflict: the page's row has the focus.
    await waitFor(() =>
      expect(screen.getByRole("listitem", { name: /2026-12-12, ok/ })).toHaveFocus(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  test("Detach and Cancel are in the same overlay; Cancel sends nothing", async () => {
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card({ owned: [conflict()] })),
      "POST /api/kb/writes/2/resolve": () => json(200, conflict({ state: "detached" })),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await resolveButton());
    let dialog = await screen.findByRole("dialog", { name: "Resolve the conflict" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(await resolveButton()).toHaveFocus();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/kb/writes/2/resolve", expect.anything());

    await userEvent.click(await resolveButton());
    dialog = await screen.findByRole("dialog", { name: "Resolve the conflict" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Detach" }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/kb/writes/2/resolve",
      expect.objectContaining({ body: JSON.stringify({ action: "detach" }) }),
    );
  });

  test("an error page offers Resume and Detach, a detached one Resume", async () => {
    const fetchMock = routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            owned: [
              owned({ id: 3, path: "projects/demo/80-Agents/daily/2026-12-11", state: "error", last_error: "boom" }),
              owned({ id: 4, path: "projects/demo/80-Agents/daily/2026-12-10", state: "detached" }),
            ],
          }),
        ),
      "POST /api/kb/writes/3/resolve": () => json(200, owned({ id: 3 })),
      "POST /api/kb/writes/4/resolve": () => json(200, owned({ id: 4 })),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByRole("button", { name: /^Detach .*2026-12-11/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Detach .*2026-12-10/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Resume .*2026-12-10/ }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/kb/writes/4/resolve",
      expect.objectContaining({ body: JSON.stringify({ action: "resume" }) }),
    );
  });

  test("with KB writes off Overwrite and Resume say why they cannot run, Detach still works", async () => {
    const fetchMock = routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            writes_enabled: false,
            owned: [conflict(), owned({ id: 4, path: "projects/demo/80-Agents/daily/2026-12-10", state: "detached" })],
          }),
        ),
      "POST /api/kb/writes/2/resolve": () => json(200, conflict({ state: "detached" })),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByText(/KB writes are off, so Beacon cannot write its pages here/)).toBeInTheDocument();
    const resume = screen.getByRole("button", { name: /^Resume/ });
    expect(resume).toHaveAttribute("aria-disabled", "true");
    expect(resume).toHaveAccessibleDescription(/KB writes are off/);
    await userEvent.click(resume);
    expect(fetchMock).not.toHaveBeenCalledWith("/api/kb/writes/4/resolve", expect.anything());

    await userEvent.click(await resolveButton());
    const dialog = await screen.findByRole("dialog", { name: "Resolve the conflict" });
    expect(within(dialog).getByRole("button", { name: "Overwrite" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(within(dialog).getByRole("button", { name: "Detach" }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/kb/writes/2/resolve",
      expect.objectContaining({ body: JSON.stringify({ action: "detach" }) }),
    );
  });

  test("a refusal is told by its code, in place, and the page is read again when its state changed", async () => {
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card({ owned: [conflict()] })),
      "POST /api/kb/writes/2/resolve": () =>
        json(409, { detail: "cannot overwrite a page in state 'ok'", code: "wrong_write_state" }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await resolveButton());
    const dialog = await screen.findByRole("dialog", { name: "Resolve the conflict" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Overwrite" }));
    // The sentence is ours, chosen by the code; the server's own wording is not shown.
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/changed in the meantime/);
    expect(within(dialog).queryByText(/cannot overwrite/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/demo/kb")).length).toBeGreaterThan(1),
    );
  });

  test("each page keeps its own request: a second page's action does not replace the first one's refusal", async () => {
    const stuck = (id: number) =>
      owned({ id, path: `projects/demo/80-Agents/daily/p${id}`, state: "error", last_error: "boom" });
    routeFetch({
      ...base,
      [KB]: () => json(200, card({ owned: [stuck(3), stuck(4)], owned_total: 2 })),
      "POST /api/kb/writes/3/resolve": () => json(409, { detail: "KB writes are off", code: "kb_writes_off" }),
      "POST /api/kb/writes/4/resolve": () => json(200, owned({ id: 4, state: "detached" })),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Resume projects/demo/80-Agents/daily/p3" }));
    const first = await screen.findByRole("listitem", { name: /p3, error/ });
    expect(await within(first).findByRole("alert")).toHaveTextContent("set BEACON_KB_WRITE_URL");

    await userEvent.click(screen.getByRole("button", { name: "Detach projects/demo/80-Agents/daily/p4" }));
    await waitFor(() => expect(screen.getByRole("listitem", { name: /p4/ })).toHaveFocus());
    expect(within(screen.getByRole("listitem", { name: /p3, error/ })).getByRole("alert")).toBeInTheDocument();
  });

  test("while one action on a page runs, its other button waits", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(200, card({ owned: [owned({ id: 3, path: "projects/demo/80-Agents/daily/p3", state: "error", last_error: "boom" })] })),
      "POST /api/kb/writes/3/resolve": () => new Promise<Response>(() => {}),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: /^Resume/ }));
    expect(screen.getByRole("button", { name: /^Detach/ })).toHaveAttribute("aria-disabled", "true");
  });

  test("a refusal because writes are off names the variable", async () => {
    routeFetch({
      ...base,
      [KB]: () => json(200, card({ owned: [owned({ id: 3, path: "projects/demo/80-Agents/daily/x", state: "error", last_error: "boom" })] })),
      "POST /api/kb/writes/3/resolve": () => json(409, { detail: "KB writes are off", code: "kb_writes_off" }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: /^Resume/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("set BEACON_KB_WRITE_URL");
  });
});

describe("ADR requests", () => {
  test("a failed request shows why and can be retried; a kb frame refreshes the tab", async () => {
    let requests: AdrRequest[] = [adrRequest()];
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card({ adr_requests: requests })),
      "POST /api/kb/adr-requests/7/retry": () => json(200, { ...requests[0], state: "pending" }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByText("the KB could not be reached")).toBeInTheDocument();
    expect(screen.getByText("db/engine · #4 · 5 attempts")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry ADR for db/engine" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/kb/adr-requests/7/retry", expect.objectContaining({ method: "POST" }));

    requests = [adrRequest({ state: "created", error: null, adr_number: 4, attempts: 6, done_at: new Date().toISOString() })];
    act(() => FakeEventSource.latest().emit("kb", { event: "adr_created", project_id: "p1" }));
    expect(await screen.findByText(/db\/engine · #4 → ADR-004/)).toBeInTheDocument();
    expect(screen.getByText("written")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry ADR/ })).not.toBeInTheDocument();
  });

  test("Retry goes away once the request is queued, and the focus goes to its row", async () => {
    let state = "failed";
    routeFetch({
      ...base,
      [KB]: () => json(200, card({ adr_requests: [adrRequest({ state })] })),
      "POST /api/kb/adr-requests/7/retry": () => {
        state = "pending";
        return json(200, adrRequest({ state }));
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Retry ADR for db/engine" }));
    await waitFor(() =>
      expect(screen.getByRole("listitem", { name: "ADR request for db/engine, pending" })).toHaveFocus(),
    );
    expect(screen.queryByRole("button", { name: /Retry ADR/ })).not.toBeInTheDocument();
  });

  test("a request with a KB page links to it in the viewer, and only through an http(s) address", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            adr_requests: [
              adrRequest({ state: "created", adr_number: 8, error: null, kb_ref: "projects/demo/30-Decisions/ADR-008 x.md" }),
            ],
          }),
        ),
    });
    const first = renderWithProviders("/projects/demo?tab=kb");
    const open = await screen.findByRole("link", { name: "Open ADR-008 in the KB viewer" });
    expect(open).toHaveAttribute("href", "https://kb.example/projects/demo/30-Decisions/ADR-008%20x.md");
    first.unmount();

    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            browse_url: "javascript:alert(1)//",
            adr_requests: [adrRequest({ state: "created", adr_number: 8, error: null, kb_ref: "x.md" })],
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await screen.findByText(/db\/engine · #4 → ADR-008/);
    expect(screen.queryByRole("link", { name: /Open ADR/ })).not.toBeInTheDocument();
  });

  test("a request that is not failed any more is a refusal that reads the list again", async () => {
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card({ adr_requests: [adrRequest()] })),
      "POST /api/kb/adr-requests/7/retry": () => json(409, { detail: "the request is created, not failed" }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Retry ADR for db/engine" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the request is created, not failed");
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/demo/kb")).length).toBeGreaterThan(1),
    );
  });
});

describe("the KB link", () => {
  const noPath = () => json(200, card({ kb_path: null, owned: [], adrs: [], canonical: [], last_poll_at: null }));

  test("with no folder the one yellow action links one; Check reads what the KB holds first", async () => {
    let linked = false;
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => (linked ? json(200, card()) : noPath()),
      "GET /api/kb/validate?path=projects%2Fdemo&project=demo": () =>
        json(200, { path: "projects/demo", exists: true, pages: 7, has_decisions: true, template_path: null, overlaps: [] }),
      "GET /api/kb/validate?path=nowhere&project=demo": () => json(422, { detail: "the KB has no pages under 'nowhere'" }),
      "PATCH /api/projects/demo": () => {
        linked = true;
        return json(200, project({ kb_path: "projects/demo" }));
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByRole("heading", { name: "No KB folder for this project" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Link a KB folder" }));
    const dialog = await screen.findByRole("dialog", { name: "Link a KB folder" });
    const field = within(dialog).getByLabelText("KB path");
    expect(field).toHaveValue("projects/demo");

    await userEvent.click(within(dialog).getByRole("button", { name: "Check" }));
    expect(await within(dialog).findByText("7 pages under projects/demo · has an ADR folder")).toBeInTheDocument();

    await userEvent.clear(field);
    await userEvent.type(field, "nowhere");
    await userEvent.click(within(dialog).getByRole("button", { name: "Check" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("the KB has no pages under 'nowhere'");

    await userEvent.clear(field);
    await userEvent.type(field, "projects/demo");
    await userEvent.click(within(dialog).getByRole("button", { name: "Link folder" }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/demo",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ kb_path: "projects/demo" }) }),
    );
    // The button is gone with the callout: the new connection card has the focus.
    await waitFor(() => expect(screen.getByRole("region", { name: "Knowledge base" })).toHaveFocus());
  });

  test("the server's refusal of a folder is shown where the folder was typed", async () => {
    routeFetch({
      ...base,
      [KB]: noPath,
      "PATCH /api/projects/demo": () =>
        json(422, { detail: "'projects/demo' overlaps the KB path of project 'other'" }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Link a KB folder" }));
    const dialog = await screen.findByRole("dialog", { name: "Link a KB folder" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Link folder" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("overlaps the KB path of project 'other'");
  });

  test("the connection card shows the folder, the last poll and whether Beacon may write", async () => {
    routeFetch({ ...base, [KB]: () => json(200, card({ writes_enabled: false })) });
    renderWithProviders("/projects/demo?tab=kb");
    const region = await screen.findByRole("region", { name: "Knowledge base" });
    expect(within(region).getByText("projects/demo")).toBeInTheDocument();
    expect(within(region).getByText("6 min ago")).toBeInTheDocument();
    expect(within(region).getByText("off")).toBeInTheDocument();
    expect(within(region).getByRole("link", { name: "Open the KB viewer" })).toHaveAttribute(
      "href",
      "https://kb.example/projects/demo",
    );
  });

  test("Unlink is confirmed with a destructive button that says what stops, then the tab offers to link again", async () => {
    let linked = true;
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => (linked ? json(200, card()) : json(200, card({ kb_path: null, owned: [], adrs: [], canonical: [] }))),
      "PATCH /api/projects/demo": () => {
        linked = false;
        return json(200, project({ kb_path: null }));
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Unlink folder…" }));
    const dialog = await screen.findByRole("dialog", { name: "Unlink the KB folder?" });
    expect(within(dialog).getByText(/Pages already in the KB stay where they are/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/projects/demo", expect.objectContaining({ method: "PATCH" }));

    await userEvent.click(within(dialog).getByRole("button", { name: "Unlink folder" }));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/demo",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ kb_path: null }) }),
    );
    expect(await screen.findByRole("heading", { name: "No KB folder for this project" })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "No KB folder for this project" }).closest("[tabindex='-1']")).toHaveFocus(),
    );
  });

  test("canceling the unlink changes nothing", async () => {
    const fetchMock = routeFetch({ ...base, [KB]: () => json(200, card()) });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Unlink folder…" }));
    const dialog = await screen.findByRole("dialog", { name: "Unlink the KB folder?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/projects/demo", expect.objectContaining({ method: "PATCH" }));
  });
});

describe("pages of the KB", () => {
  test("ADRs show their status as a word and canonical pages open in the viewer, each segment encoded", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            adrs: [
              { path: "a/ADR-001", title: "ADR-001 One", adr_number: 1, status: "superseded" },
              { path: "a/ADR-002", title: "ADR-002 Two", adr_number: 2, status: "accepted" },
            ],
            canonical: [{ path: "projects/a b/index", title: "Index", adr_number: null, status: null }],
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=kb");
    const decisions = await screen.findByRole("region", { name: "Accepted decisions" });
    expect(within(decisions).getByText("superseded")).toBeInTheDocument();
    expect(within(decisions).getByText("accepted")).toBeInTheDocument();
    const open = within(screen.getByRole("region", { name: "Canonical pages" })).getByRole("link", {
      name: "Open Index in the KB viewer",
    });
    expect(open).toHaveAttribute("href", "https://kb.example/projects/a%20b/index");
    expect(open).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
  });

  test("a viewer address that is not http(s) gives no link, and titles from the KB stay text", async () => {
    routeFetch({
      ...base,
      [KB]: () =>
        json(
          200,
          card({
            browse_url: "javascript:alert(1)//",
            canonical: [{ path: "x/y", title: "<img src=x onerror=alert(1)>", adr_number: null, status: null }],
            adr_requests: [adrRequest({ subject: "<b>bold</b>", state: "created", adr_number: 1, error: null })],
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(screen.getByText(/<b>bold<\/b> · #4/)).toBeInTheDocument();
    expect(document.querySelector("img, b")).toBeNull();
    expect(screen.queryByRole("link", { name: /Open/ })).not.toBeInTheDocument();
    expect(document.querySelector("a[href^='javascript']")).toBeNull();
  });
});

describe("Re-read now", () => {
  const REFRESH = "POST /api/projects/demo/kb/refresh";
  const STATUS = "GET /api/kb/status";
  const reads = (fetchMock: ReturnType<typeof routeFetch>, suffix = "/api/kb/status") =>
    fetchMock.mock.calls.filter(([url]) => String(url).endsWith(suffix)).length;

  /**
   * Click `button` (Re-read now, or Retry) and wait until the panel waits for the poll. "Reading the
   * KB…" shows while the request is still on its way, before the poll and give-up timers start; the
   * first status read goes out in the same commit that starts them. A fake clock advanced before
   * then would start them late, and a timer the test counts on would not have run.
   */
  const askToReread = async (fetchMock: ReturnType<typeof routeFetch>, button: HTMLElement) => {
    const before = reads(fetchMock);
    await userEvent.click(button);
    await waitFor(() => expect(reads(fetchMock)).toBeGreaterThan(before));
  };

  afterEach(() => vi.useRealTimers());

  test("is an ordinary (secondary) button, not the card's yellow one", async () => {
    routeFetch({ ...base, [KB]: () => json(200, card()) });
    renderWithProviders("/projects/demo?tab=kb");
    expect(await screen.findByRole("button", { name: "Re-read now" })).toHaveAttribute("data-variant", "secondary");
  });

  test("the status line is a live region that is on the page, empty, before the read is asked for", async () => {
    routeFetch({ ...base, [KB]: () => json(200, card()) });
    renderWithProviders("/projects/demo?tab=kb");
    await screen.findByRole("button", { name: "Re-read now" });

    // Not `hidden`: that would take it out of the accessibility tree, and its first words would be an insertion.
    const region = screen.getAllByRole("status").find((element) => element.matches(".pk-note"));
    expect(region).toBeEmptyDOMElement();
  });

  test("asks for the read, waits while the KB status shows the old poll, and says done once Last poll catches up", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let lastPoll = new Date(Date.now() - 6 * 60_000).toISOString();
    let requestedAt = "";
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card()),
      [STATUS]: () => json(200, kbStatus({ last_poll_at: lastPoll, last_ok_at: lastPoll })),
      [REFRESH]: () => {
        requestedAt = new Date().toISOString();
        return json(202, { queued: true, requested_at: requestedAt });
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    const button = await screen.findByRole("button", { name: "Re-read now" });
    await askToReread(fetchMock, button);

    expect(fetchMock).toHaveBeenCalledWith("/api/projects/demo/kb/refresh", expect.objectContaining({ method: "POST" }));
    expect(await screen.findByText("Reading the KB…")).toBeInTheDocument();
    expect(button).toHaveAttribute("aria-busy", "true");

    // The status is read again while the poll has not run, and the wait goes on.
    const before = reads(fetchMock, "/api/kb/status");
    await act(() => vi.advanceTimersByTimeAsync(4100));
    expect(reads(fetchMock, "/api/kb/status")).toBeGreaterThan(before);
    expect(screen.getByText("Reading the KB…")).toBeInTheDocument();

    // A poll that started before the request does not count: the wait goes on.
    lastPoll = new Date(Date.parse(requestedAt) - 1000).toISOString();
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(screen.getByText("Reading the KB…")).toBeInTheDocument();

    lastPoll = new Date(Date.parse(requestedAt) + 1000).toISOString();
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByText("Done: the KB was read again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-read now" })).not.toHaveAttribute("aria-busy");

    // Done: the status is not read on a timer any more.
    const settled = reads(fetchMock);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads(fetchMock)).toBe(settled);
  });

  test("when the poll does not run in time it stops asking and says it is still waiting", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card()),
      [STATUS]: () => json(200, kbStatus({ last_poll_at: "2026-11-21T12:00:00Z", last_ok_at: "2026-11-21T12:00:00Z" })),
      [REFRESH]: () => json(202, { queued: true, requested_at: new Date().toISOString() }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await askToReread(fetchMock, await screen.findByRole("button", { name: "Re-read now" }));
    expect(screen.getByText("Reading the KB…")).toBeInTheDocument();

    // In act: React draws what the give-up timer changed before the check, instead of on its own
    // schedule, which a busy machine may run after it.
    await act(() => vi.advanceTimersByTimeAsync(91_000));
    expect(screen.getByText(/Still waiting: the read is queued/)).toBeInTheDocument();
    expect(screen.queryByText("Reading the KB…")).not.toBeInTheDocument();
    const settled = reads(fetchMock);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads(fetchMock)).toBe(settled);
    // It can be asked for again.
    expect(screen.getByRole("button", { name: "Re-read now" })).not.toHaveAttribute("aria-busy");
  });

  test("a poll that ran but could not read the KB is a failure with its error and Retry, never Done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let requestedAt = "";
    let status = kbStatus({ last_poll_at: "2026-11-21T12:00:00Z", last_ok_at: "2026-11-21T12:00:00Z" });
    const fetchMock = routeFetch({
      ...base,
      [KB]: () => json(200, card()),
      [STATUS]: () => json(200, status),
      [REFRESH]: () => {
        requestedAt = new Date().toISOString();
        return json(202, { queued: true, requested_at: requestedAt });
      },
    });
    renderWithProviders("/projects/demo?tab=kb");
    await askToReread(fetchMock, await screen.findByRole("button", { name: "Re-read now" }));
    expect(screen.getByText("Reading the KB…")).toBeInTheDocument();

    // The poll ran after the request (last_poll_at moved) but the read failed (last_ok_at did not).
    status = kbStatus({
      last_poll_at: new Date(Date.parse(requestedAt) + 1000).toISOString(),
      last_ok_at: "2026-11-21T12:00:00Z",
      last_error: "the KB answered 503 <b>down</b>",
    });
    await act(() => vi.advanceTimersByTimeAsync(2100));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The read failed: the KB answered 503 <b>down</b>");
    expect(alert.querySelector("b")).toBeNull();
    expect(screen.queryByText(/Done: the KB was read again/)).not.toBeInTheDocument();
    expect(screen.queryByText("Reading the KB…")).not.toBeInTheDocument();
    // The wait is over: the status is not read on a timer any more.
    const settled = reads(fetchMock);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads(fetchMock)).toBe(settled);

    // Retry asks again, and a poll that reads the KB then says done.
    await askToReread(fetchMock, within(alert).getByRole("button", { name: "Retry" }));
    expect(screen.getByText("Reading the KB…")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    status = kbStatus({
      last_poll_at: new Date(Date.parse(requestedAt) + 1000).toISOString(),
      last_ok_at: new Date(Date.parse(requestedAt) + 1000).toISOString(),
      last_error: null,
    });
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByText("Done: the KB was read again.")).toBeInTheDocument();
  });

  test.each([
    ["kb_off", /The KB link is off: set BEACON_KB_URL/],
    ["kb_no_path", /no KB folder, so there is nothing to read/],
    ["project_archived", /This project is archived/],
  ])("a refusal with the code %s is told in the panel's words, not the server's", async (code, words) => {
    routeFetch({
      ...base,
      [KB]: () => json(200, card()),
      [REFRESH]: () => json(409, { detail: "server wording that must not show", code }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Re-read now" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(words);
    expect(screen.queryByText(/server wording that must not show/)).not.toBeInTheDocument();
    expect(screen.queryByText("Reading the KB…")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-read now" })).not.toHaveAttribute("aria-busy");
  });

  test("asking again after a refusal clears it", async () => {
    let refuse = true;
    routeFetch({
      ...base,
      [KB]: () => json(200, card()),
      [REFRESH]: () =>
        refuse
          ? json(409, { detail: "archived", code: "project_archived" })
          : json(202, { queued: true, requested_at: new Date().toISOString() }),
    });
    renderWithProviders("/projects/demo?tab=kb");
    await userEvent.click(await screen.findByRole("button", { name: "Re-read now" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();

    refuse = false;
    await userEvent.click(screen.getByRole("button", { name: "Re-read now" }));
    expect(await screen.findByText("Reading the KB…")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
