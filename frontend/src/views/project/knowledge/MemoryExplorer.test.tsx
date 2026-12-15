import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { KnowledgeOverview, MemoryChunk, MemorySearch } from "../../../api/kb";
import {
  FakeEventSource,
  json,
  knowledgeInventory,
  memoryChunk,
  project,
  renderWithProviders,
  routeFetch,
} from "../../../test/fakes";
import { stubViewport } from "../../../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const MEMORY = "GET /api/projects/demo/knowledge/memory";
const CHUNK = (id: number) => `GET /api/projects/demo/knowledge/memory/${id}`;
const noPages: KnowledgeOverview = {
  embedding_enabled: true,
  pages: [],
  shared_total: 0,
  not_shared: 0,
};
const inventory = knowledgeInventory({
  memory: [
    {
      kind: "transcript_window",
      total: 40,
      embedded: 38,
      pending: 2,
      skipped: 0,
      newest_at: "2026-11-28T11:00:00Z",
    },
    {
      kind: "ledger_entry",
      total: 12,
      embedded: 12,
      pending: 0,
      skipped: 3,
      newest_at: "2026-11-28T11:00:00Z",
    },
  ],
});
const page = (chunks: MemoryChunk[], total = chunks.length, next_before: number | null = null) =>
  json(200, { chunks, next_before, total });
const detail = (id: number, content: string, extra: Record<string, unknown> = {}) =>
  json(200, {
    ...memoryChunk({ id }),
    content,
    truncated: false,
    source: null,
    ...extra,
  });
const base = {
  "GET /api/projects/demo": () => json(200, project()),
  "GET /api/sessions?project=demo": () => json(200, []),
  "GET /api/projects/demo/knowledge": () => json(200, noPages),
  "GET /api/projects/demo/knowledge/inventory": () => json(200, inventory),
  [MEMORY]: () => page([]),
};

const explorer = async () => screen.findByRole("region", { name: "Memory" });
const params = (router: { state: { location: { search: string } } }) =>
  new URLSearchParams(router.state.location.search);

describe("the count tiles", () => {
  test("count what is kept, link to where it lives, and describe their pictures in words", async () => {
    routeFetch({
      ...base,
      "GET /api/projects/demo/knowledge/inventory": () =>
        json(
          200,
          knowledgeInventory({
            ...inventory,
            embedding_enabled: false,
            tasks: { by_status: { queued: 2, assigned: 1, in_progress: 2, done: 3 } },
            ledger: { by_visibility: { shared: 5, private: 1 }, retracted: 1 },
            kb_pages: { shared: 2, not_shared: 7 },
            memory_without_project: 6,
          }),
        ),
    });
    renderWithProviders("/projects/demo?tab=knowledge");

    const tasks = await screen.findByRole("region", { name: "Tasks" });
    expect(within(tasks).getByRole("link", { name: "Tasks" })).toHaveAttribute("href", "/tasks?project=demo");
    // Assigned and in progress are one slice, "active", as on the board.
    expect(within(tasks).getByRole("img", { name: "8 tasks: 2 queued, 3 active, 3 done" })).toBeInTheDocument();

    const ledger = screen.getByRole("region", { name: "Ledger" });
    expect(within(ledger).getByRole("link", { name: "Ledger" })).toHaveAttribute("href", "/projects/demo?tab=ledger");
    expect(within(ledger).getByText("6")).toBeInTheDocument();
    for (const row of ["shared", "private", "retracted"]) expect(within(ledger).getByText(row)).toBeInTheDocument();

    const kb = screen.getByRole("region", { name: "KB pages" });
    expect(within(kb).getByRole("link", { name: "KB pages" })).toHaveAttribute("href", "/projects/demo?tab=kb");
    expect(within(kb).getByText("of 9 shared")).toBeInTheDocument();

    const memory = screen.getByRole("region", { name: "Memory chunks" });
    expect(within(memory).getByText("52")).toBeInTheDocument();
    expect(
      within(memory).getByRole("img", { name: "Memory chunks by kind: 40 transcript, 12 ledger" }),
    ).toBeInTheDocument();
    expect(within(memory).getByText("2", { selector: "b" })).toBeInTheDocument();
    expect(within(memory).getByText(/waiting for the worker/)).toBeInTheDocument();
    expect(within(memory).getByText(/skipped by search/)).toBeInTheDocument();

    expect(screen.getByText("Embeddings are off")).toBeInTheDocument();
    expect(screen.getByText(/6 chunks belong to no project/)).toBeInTheDocument();
  });

  test("a project with nothing kept says what each tile would count", async () => {
    routeFetch({
      ...base,
      "GET /api/projects/demo/knowledge/inventory": () => json(200, knowledgeInventory()),
    });
    renderWithProviders("/projects/demo?tab=knowledge");
    expect(await screen.findByText("No task yet.")).toBeInTheDocument();
    expect(screen.getByText("No entries yet.")).toBeInTheDocument();
    expect(screen.getByText(/No page in the project’s KB folder/)).toBeInTheDocument();
    expect(screen.getByText(/No memory yet: chunks are cut as sessions run/)).toBeInTheDocument();
  });

  test("while counting they are busy skeletons, and a failed count does not take the explorer down", async () => {
    routeFetch({
      ...base,
      "GET /api/projects/demo/knowledge/inventory": () => json(500, { detail: "inventory broke" }),
      [MEMORY]: () => page([memoryChunk({ id: 30 })]),
      [CHUNK(30)]: () => detail(30, "demo > session s1\ntext"),
    });
    renderWithProviders("/projects/demo?tab=knowledge");
    const alert = await screen.findByText("Could not count what Beacon keeps");
    expect(alert.closest("[role='alert']")).toHaveTextContent("inventory broke");
    expect(await screen.findByRole("button", { name: /#30/ })).toBeInTheDocument();
  });

  test("on a phone they are a strip that a keyboard can reach, memory first", async () => {
    stubViewport(true);
    routeFetch({ ...base });
    renderWithProviders("/projects/demo?tab=knowledge");
    const strip = await screen.findByRole("group", { name: "What Beacon keeps" });
    expect(strip).toHaveAttribute("tabindex", "0");
    const names = within(strip).getAllByRole("region").map((region) => region.querySelector("h3")?.textContent);
    expect(names).toEqual(["Memory chunks", "Tasks", "Ledger", "KB pages"]);
  });
});

describe("the list", () => {
  test("shows where each chunk came from, how many exist in all, and pages with `before`", async () => {
    routeFetch({
      ...base,
      [MEMORY]: () =>
        page(
          [memoryChunk({ id: 30, preview: "demo > session s1\nnewest words" }), memoryChunk({ id: 29 })],
          227,
          29,
        ),
      [`${MEMORY}?before=29`]: () => page([memoryChunk({ id: 10, preview: "oldest" })], 227),
      [CHUNK(30)]: () => detail(30, "demo > session s1\nnewest words"),
    });
    renderWithProviders("/projects/demo?tab=knowledge");
    const memory = await explorer();
    const item = await within(memory).findByRole("button", { name: /#30/ });
    // The header line is the title, without the project; the rest is the preview.
    expect(within(item).getByText("session s1")).toBeInTheDocument();
    expect(within(item).getByText("newest words")).toBeInTheDocument();
    expect(within(memory).getByText("2 loaded · 227 in total")).toBeInTheDocument();

    await userEvent.click(within(memory).getByRole("button", { name: "Load older" }));
    const older = await within(memory).findByRole("button", { name: /#10/ });
    expect(within(memory).queryByRole("button", { name: "Load older" })).not.toBeInTheDocument();
    // The button went with the last page: the focus is on the first chunk that came in.
    await waitFor(() => expect(older).toHaveFocus());
  });

  test("a failure to load older chunks is shown next to the button and the list stays", async () => {
    routeFetch({
      ...base,
      [MEMORY]: () => page([memoryChunk({ id: 30 })], 5, 30),
      [`${MEMORY}?before=30`]: () => json(500, { detail: "older broke" }),
      [CHUNK(30)]: () => detail(30, "demo > session s1\nx"),
    });
    renderWithProviders("/projects/demo?tab=knowledge");
    const memory = await explorer();
    await userEvent.click(await within(memory).findByRole("button", { name: "Load older" }));
    expect(await within(memory).findByText("older broke")).toBeInTheDocument();
    expect(within(memory).getByRole("button", { name: /#30/ })).toBeInTheDocument();
  });

  test("an empty memory says what to wait for; filters that match nothing offer to be cleared", async () => {
    routeFetch({ ...base });
    const first = renderWithProviders("/projects/demo?tab=knowledge");
    expect(await within(await explorer()).findByText("Nothing is kept yet")).toBeInTheDocument();
    first.unmount();

    routeFetch({ ...base, [`${MEMORY}?kind=kb_page`]: () => page([]) });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge&kind=kb_page");
    const memory = await explorer();
    expect(await within(memory).findByText("No chunk passes these filters")).toBeInTheDocument();
    await userEvent.click(within(memory).getAllByRole("button", { name: /Clear/ })[0]);
    expect(params(router).getAll("kind")).toEqual([]);
  });

  test("a chunk search would skip is marked in words: why, and that the chat will not see it", async () => {
    routeFetch({
      ...base,
      [MEMORY]: () =>
        page([
          memoryChunk({
            id: 30,
            kind: "ledger_entry",
            visibility: "private",
            embedded: false,
            excluded: ["quarantined", "private"],
          }),
          memoryChunk({ id: 31, kind: "ledger_entry", visibility: "shared", excluded: ["retracted"] }),
        ]),
      [CHUNK(30)]: () => detail(30, "demo > ledger finding\nx"),
    });
    renderWithProviders("/projects/demo?tab=knowledge");
    const quarantined = await within(await explorer()).findByRole("button", { name: /#30/ });
    expect(within(quarantined).getByText("quarantined · hidden from chat")).toBeInTheDocument();
    expect(within(quarantined).getByText("private")).toBeInTheDocument();
    expect(within(quarantined).getByText("waiting for the worker")).toBeInTheDocument();
    const retracted = within(await explorer()).getByRole("button", { name: /#31/ });
    expect(within(retracted).getByText("retracted · hidden from chat")).toBeInTheDocument();
  });

  test("failed reads are shown as alerts with what failed", async () => {
    routeFetch({ ...base, [MEMORY]: () => json(500, { detail: "memory broke" }) });
    renderWithProviders("/projects/demo?tab=knowledge");
    const alert = await within(await explorer()).findByRole("alert");
    expect(alert).toHaveTextContent("Could not load the memory");
    expect(alert).toHaveTextContent("memory broke");
  });
});

describe("filters", () => {
  test("go to the address and to the server, in the filter's order, and can be cleared", async () => {
    const fetchMock = routeFetch({
      ...base,
      [MEMORY]: () => page([memoryChunk({ id: 30 })], 40),
      [`${MEMORY}?kind=transcript_window&kind=ledger_entry`]: () =>
        page([memoryChunk({ id: 7, kind: "ledger_entry" })], 12),
      [`${MEMORY}?kind=transcript_window&kind=ledger_entry&skipped=true`]: () => page([], 0),
      [CHUNK(30)]: () => detail(30, "demo > session s1\nx"),
      [CHUNK(7)]: () => detail(7, "demo > ledger\nx"),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge");
    const memory = await explorer();
    await within(memory).findByRole("button", { name: /#30/ });

    // Ticked in the other order, sent in the filter's order.
    await userEvent.click(within(memory).getByRole("checkbox", { name: /^Ledger 12/ }));
    await userEvent.click(within(memory).getByRole("checkbox", { name: /^Transcript 40/ }));
    expect(await within(memory).findByRole("button", { name: /#7/ })).toBeInTheDocument();
    expect(params(router).getAll("kind")).toEqual(["transcript_window", "ledger_entry"]);
    expect(within(memory).getByText("1 loaded · 12 in total")).toBeInTheDocument();

    await userEvent.click(within(memory).getByRole("checkbox", { name: /^Skipped by search/ }));
    expect(await within(memory).findByText("No chunk passes these filters")).toBeInTheDocument();
    expect(params(router).get("skipped")).toBe("yes");

    await userEvent.click(within(memory).getByRole("button", { name: /From/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Last 7 days" }));
    expect(params(router).get("from")).toBe("week");
    expect(
      fetchMock.mock.calls.some(([url]) =>
        /\?kind=transcript_window&kind=ledger_entry&skipped=true&since=\d{4}-/.test(String(url)),
      ),
    ).toBe(true);

    await userEvent.click(within(memory).getAllByRole("button", { name: "Clear" })[0]);
    expect(await within(memory).findByRole("button", { name: /#30/ })).toBeInTheDocument();
    expect([...params(router).keys()].filter((key) => key !== "tab")).toEqual([]);
    // Clear went with the filters it cleared: the focus is on the first chip, not lost.
    expect(within(memory).getByRole("checkbox", { name: /^Transcript/ })).toHaveFocus();
  });

  test("the embedding chips swap rather than add up, and a link with filters opens with them on", async () => {
    const fetchMock = routeFetch({
      ...base,
      [`${MEMORY}?embedded=false`]: () => page([memoryChunk({ id: 5, embedded: false })], 2),
      [`${MEMORY}?embedded=true`]: () => page([memoryChunk({ id: 6 })], 50),
      [CHUNK(5)]: () => detail(5, "demo > s\nx"),
      [CHUNK(6)]: () => detail(6, "demo > s\nx"),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge&embedded=no");
    const memory = await explorer();
    const waiting = within(memory).getByRole("checkbox", { name: /^Waiting for the worker/ });
    expect(waiting).toBeChecked();
    expect(await within(memory).findByRole("button", { name: /#5/ })).toBeInTheDocument();

    await userEvent.click(within(memory).getByRole("checkbox", { name: /^Embedded/ }));
    expect(params(router).get("embedded")).toBe("yes");
    expect(within(memory).getByRole("checkbox", { name: /^Waiting for the worker/ })).not.toBeChecked();
    expect(await within(memory).findByRole("button", { name: /#6/ })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(`/api/projects/demo/knowledge/memory?embedded=true`, expect.anything());
  });

  test("on a phone the kinds are a strip and the rest is behind the Filters button", async () => {
    stubViewport(true);
    routeFetch({ ...base, [MEMORY]: () => page([memoryChunk({ id: 30 })]) });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge");
    const memory = await explorer();
    expect(within(memory).getByRole("group", { name: "Kind" })).toBeInTheDocument();
    expect(within(memory).queryByRole("checkbox", { name: /^Embedded/ })).not.toBeInTheDocument();

    await userEvent.click(within(memory).getByRole("button", { name: "Filters" }));
    const sheet = await screen.findByRole("dialog", { name: "Filters" });
    await userEvent.click(within(sheet).getByRole("checkbox", { name: /^Skipped by search/ }));
    expect(params(router).get("skipped")).toBe("yes");
    await userEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // The button says how many are on.
    expect(within(memory).getByRole("button", { name: "Filters (1 on)" })).toHaveFocus();
  });
});

describe("search", () => {
  const found: MemorySearch = {
    mode: "text_only",
    note: "the embedder did not answer in time",
    hits: [
      {
        id: 7,
        kind: "ledger_entry",
        source_id: "e1",
        session_id: null,
        source_at: "2026-11-28T11:00:00Z",
        score: 0.4213,
        content: "demo > ledger note\n<b>use pytest</b>",
        truncated: false,
      },
    ],
  };

  test("runs like the chat's, by kind only, keeps its words in the address and Clear goes back to the list", async () => {
    const fetchMock = routeFetch({
      ...base,
      [`${MEMORY}?kind=ledger_entry`]: () => page([memoryChunk({ id: 30 })], 1),
      "POST /api/projects/demo/knowledge/memory/search": () => json(200, found),
      [CHUNK(30)]: () => detail(30, "demo > s\nx"),
      [CHUNK(7)]: () => detail(7, "demo > ledger note\nuse pytest"),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge&kind=ledger_entry");
    const memory = await explorer();
    const search = within(memory).getByRole("search", { name: "Search the memory" });
    expect(within(search).getByRole("button", { name: "Search" })).toBeDisabled();

    await userEvent.type(within(search).getByRole("searchbox", { name: "Search like the chat does" }), " tests ");
    await userEvent.click(within(search).getByRole("button", { name: "Search" }));

    const hit = await within(memory).findByRole("button", { name: /#7/ });
    expect(within(hit).getByText("0.421")).toBeInTheDocument();
    // The hit's text is text: no markup came out of it.
    expect(within(hit).getByText("<b>use pytest</b>")).toBeInTheDocument();
    expect(hit.querySelector("b")).toBeNull();
    expect(within(memory).getByText(/1 hit · Full text only: by words\. the embedder did not answer/)).toBeInTheDocument();
    expect(params(router).get("q")).toBe("tests");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/demo/knowledge/memory/search",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ q: "tests", kinds: ["ledger_entry"] }),
      }),
    );
    // A search takes the kind only: the other filters wait and say so.
    expect(within(memory).getByRole("checkbox", { name: /^Skipped by search/ })).toBeDisabled();
    expect(within(memory).getByText("A search filters by kind only.")).toBeInTheDocument();

    // The form is drawn again for the searched words (Back restores what was typed): ask again.
    const searched = within(memory).getByRole("search", { name: "Search the memory" });
    await userEvent.click(within(searched).getByRole("button", { name: "Clear" }));
    expect(await within(memory).findByRole("button", { name: /#30/ })).toBeInTheDocument();
    expect(params(router).get("q")).toBeNull();
    expect(within(memory).getByRole("checkbox", { name: /^Skipped by search/ })).toBeEnabled();
    // The Clear button is gone with the search: the focus is back in the box.
    expect(within(memory).getByRole("searchbox", { name: "Search like the chat does" })).toHaveFocus();
  });

  test("a link with the words searches at once, and a search with no hit says so", async () => {
    routeFetch({
      ...base,
      "POST /api/projects/demo/knowledge/memory/search": () => json(200, { hits: [], mode: "hybrid", note: null }),
    });
    renderWithProviders("/projects/demo?tab=knowledge&q=nothing");
    const memory = await explorer();
    expect(await within(memory).findByText("Nothing found")).toBeInTheDocument();
    expect(within(memory).getByRole("searchbox", { name: "Search like the chat does" })).toHaveValue("nothing");
  });

  test("a refused search is an alert, not an empty list", async () => {
    routeFetch({
      ...base,
      "POST /api/projects/demo/knowledge/memory/search": () => json(409, { detail: "search needs an embedding model" }),
    });
    renderWithProviders("/projects/demo?tab=knowledge&q=x");
    const alert = await within(await explorer()).findByRole("alert");
    expect(alert).toHaveTextContent("The search failed");
    expect(alert).toHaveTextContent("search needs an embedding model");
  });
});

describe("a chunk", () => {
  test("opens in full as text beside the list, shows where it came from, and the arrows walk the list", async () => {
    const hostile = "demo > session s1\n<script>alert(1)</script> **bold**";
    routeFetch({
      ...base,
      [MEMORY]: () => page([memoryChunk({ id: 30 }), memoryChunk({ id: 29 })], 2),
      [CHUNK(30)]: () => detail(30, hostile, { truncated: true, source: { kind: "session", ref: "s1" } }),
      [CHUNK(29)]: () => detail(29, "demo > session s1\nolder text"),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge");
    const memory = await explorer();

    // The newest chunk is open beside the list until another is picked.
    const first = await within(memory).findByRole("button", { name: /#30/ });
    expect(first).toHaveAttribute("aria-current", "true");
    const panel = await within(memory).findByRole("article", { name: "Chunk 30" });
    expect(await within(panel).findByLabelText("Text of chunk 30")).toHaveTextContent("<script>alert(1)</script> **bold**");
    expect(document.querySelector("script, strong")).toBeNull();
    expect(within(panel).getByText(/cut short/)).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "Open the session" })).toHaveAttribute("href", "/sessions/s1");
    // Unavailable but still focusable: a button that disables itself under the focus would drop it.
    expect(within(panel).getByRole("button", { name: "Newer" })).toHaveAttribute("aria-disabled", "true");

    // Picking one puts it in the address; ↓ on the focused item moves on and takes the focus along.
    await userEvent.click(first);
    expect(params(router).get("item")).toBe("30");
    await userEvent.keyboard("{ArrowDown}");
    expect(within(memory).getByRole("button", { name: /#29/ })).toHaveFocus();
    expect(await within(memory).findByLabelText("Text of chunk 29")).toHaveTextContent("older text");

    await userEvent.click(within(memory).getByRole("button", { name: "Newer" }));
    expect(await within(memory).findByLabelText("Text of chunk 30")).toBeInTheDocument();
  });

  test("a link with an item opens that chunk, with its kind, number and facts", async () => {
    routeFetch({
      ...base,
      [CHUNK(30)]: () =>
        detail(30, "demo > session s1\nlinked text", { chunk_no: 3, embedded: false, source: { kind: "session", ref: "s1" } }),
    });
    renderWithProviders("/projects/demo?tab=knowledge&item=30");
    const panel = await screen.findByRole("article", { name: "Chunk 30" });
    expect(await within(panel).findByLabelText("Text of chunk 30")).toHaveTextContent("linked text");
    expect(within(panel).getByText("Transcript window · chunk 3")).toBeInTheDocument();
    expect(within(panel).getAllByText("waiting for the worker").length).toBeGreaterThan(0);
    expect(within(panel).getByText("found by search")).toBeInTheDocument();
    expect(within(panel).getByText("none (only ledger entries carry one)")).toBeInTheDocument();
    expect(within(panel).getByText("#30")).toBeInTheDocument();
  });

  test("a chunk search skips says in its panel why, in a sentence", async () => {
    routeFetch({
      ...base,
      [CHUNK(30)]: () => detail(30, "demo > ledger finding\nsecret-ish", { kind: "ledger_entry", excluded: ["quarantined", "private"], visibility: "private" }),
    });
    renderWithProviders("/projects/demo?tab=knowledge&item=30");
    const panel = await screen.findByRole("article", { name: "Chunk 30" });
    expect(await within(panel).findByText("quarantined · hidden from chat")).toBeInTheDocument();
    expect(within(panel).getByText(/machine or session that wrote the entry is quarantined/)).toBeInTheDocument();
    expect(within(panel).getByText(/entry is private/)).toBeInTheDocument();
    expect(within(panel).queryByText("found by search")).not.toBeInTheDocument();
  });

  test("a quarantined chunk shows the reason as text in its panel and in the tag's tooltip", async () => {
    const quarantine = {
      quarantined_reason: "<img src=x onerror=alert(1)> see https://evil.example/x",
      quarantined_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
      quarantined_by: "human",
    };
    routeFetch({
      ...base,
      [MEMORY]: () => page([memoryChunk({ id: 30, kind: "ledger_entry", excluded: ["quarantined"], ...quarantine })]),
      [CHUNK(30)]: () => detail(30, "demo > ledger finding\nx", { kind: "ledger_entry", excluded: ["quarantined"], ...quarantine }),
    });
    const { container } = renderWithProviders("/projects/demo?tab=knowledge&item=30");
    const panel = await screen.findByRole("article", { name: "Chunk 30" });
    expect(await within(panel).findByText(/by you:/)).toHaveTextContent(
      "Quarantined 3 h ago by you: “<img src=x onerror=alert(1)> see https://evil.example/x”.",
    );
    const row = await within(await explorer()).findByRole("button", { name: /#30/ });
    expect(within(row).getByText("quarantined · hidden from chat").closest(".ui-tag")).toHaveAttribute(
      "title",
      "Quarantined 3 h ago by you: “<img src=x onerror=alert(1)> see https://evil.example/x”.",
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a[href*='evil']")).toBeNull();
  });

  test("a chunk that no longer exists says so instead of failing", async () => {
    routeFetch({ ...base, [CHUNK(99)]: () => json(404, { detail: "no such chunk" }) });
    renderWithProviders("/projects/demo?tab=knowledge&item=99");
    expect(await screen.findByText("This chunk is gone")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("a failed read of one chunk is an alert with Retry", async () => {
    routeFetch({ ...base, [CHUNK(30)]: () => json(500, { detail: "chunk broke" }) });
    renderWithProviders("/projects/demo?tab=knowledge&item=30");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load this chunk");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  test("on a phone the list and the chunk take turns, and Back returns to the same list", async () => {
    stubViewport(true);
    routeFetch({
      ...base,
      [`${MEMORY}?kind=transcript_window`]: () => page([memoryChunk({ id: 30 })]),
      [CHUNK(30)]: () => detail(30, "demo > session s1\nphone text"),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge&kind=transcript_window");
    const memory = await explorer();
    // Nothing is open until a chunk is picked.
    expect(within(memory).queryByRole("article")).not.toBeInTheDocument();
    await userEvent.click(await within(memory).findByRole("button", { name: /#30/ }));

    expect(await within(memory).findByLabelText("Text of chunk 30")).toHaveTextContent("phone text");
    expect(within(memory).queryByRole("button", { name: /#30/ })).not.toBeInTheDocument();
    // The full page has a page heading of its own: the project's header is not there to be one.
    expect(within(memory).getByRole("heading", { level: 1, name: "session s1" })).toBeInTheDocument();
    // The opened chunk is a page of its own: the top bar names it.
    expect(document.title).toContain("Chunk #30");

    await userEvent.click(within(memory).getByRole("link", { name: /Back to Memory · / }));
    expect(await within(memory).findByRole("button", { name: /#30/ })).toBeInTheDocument();
    // The way back keeps the filters.
    expect(params(router).getAll("kind")).toEqual(["transcript_window"]);
    expect(params(router).get("item")).toBeNull();
  });
});

describe("tabs and address", () => {
  test("switching to the shared pages drops the memory's search, filters and chunk", async () => {
    routeFetch({
      ...base,
      "GET /api/projects/demo/knowledge": () => json(200, { ...noPages, pages: [], shared_total: 4 }),
      "POST /api/projects/demo/knowledge/memory/search": () => json(200, { hits: [], mode: "hybrid", note: null }),
    });
    const { router } = renderWithProviders("/projects/demo?tab=knowledge&q=x&kind=kb_page&item=3");
    await userEvent.click(await screen.findByRole("radio", { name: /^Shared pages/ }));
    expect(router.state.location.search).toBe("?tab=knowledge&browse=pages");
    await waitFor(() => expect(screen.getByRole("region", { name: "Shared pages" })).toBeInTheDocument());
  });
});
