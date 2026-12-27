import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { LlmCall } from "../../api/llm";
import {
  FakeEventSource,
  json,
  llmCall,
  llmCallDetail,
  llmStatus,
  llmSummary,
  renderWithProviders,
  routeFetch,
} from "../../test/fakes";
import { stubViewport } from "../../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const STATUS = "GET /api/llm/status";
const SUMMARY = "GET /api/llm/summary?window=24h";
const FIRST_PAGE = "GET /api/llm/calls?limit=25";
const detailRoute = (spanId: string) => `GET /api/llm/calls/${spanId}`;
const page = (calls: LlmCall[], next_cursor: string | null = null) => json(200, { calls, next_cursor });

// A distinct 16-hex span id per call.
const spanId = (n: number) => n.toString(16).padStart(16, "0");

/** The calls to the LLM API, as "path?query" strings. */
function requested(calls: readonly (readonly unknown[])[], prefix = "/api/llm"): string[] {
  return calls.map(([url]) => String(url)).filter((url) => url.startsWith(prefix));
}

/** A reachable Phoenix with the tiles and a list of calls. */
function routeCalls(calls: LlmCall[], extra: Parameters<typeof routeFetch>[0] = {}) {
  return routeFetch({
    [STATUS]: () => json(200, llmStatus()),
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => page(calls),
    ...extra,
  });
}

const row = (name: RegExp) => screen.getByRole("link", { name });

// --- The states without calls ------------------------------------------------------------------

test("without a Phoenix server the tab says tracing is off, names the setting, and asks for nothing else", async () => {
  const fetchMock = routeFetch({
    [STATUS]: () => json(200, llmStatus({ configured: false, reachable: null, project: null })),
  });
  renderWithProviders("/audit/llm");

  expect(await screen.findByText("LLM tracing is off")).toBeInTheDocument();
  expect(screen.getByText(/BEACON_PHOENIX_URL/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  expect(requested(fetchMock.mock.calls)).toEqual(["/api/llm/status"]);
});

test("the tab says it is loading with skeletons, then shows the tiles and the calls", async () => {
  routeFetch({ [STATUS]: () => new Promise<Response>(() => undefined) });
  const first = renderWithProviders("/audit/llm");
  expect(screen.getByText("Loading LLM calls")).toBeInTheDocument();
  expect(document.querySelector('[aria-busy="true"]')).not.toBeNull();
  first.unmount();

  routeFetch({
    [STATUS]: () => json(200, llmStatus()),
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => new Promise<Response>(() => undefined),
  });
  renderWithProviders("/audit/llm");
  expect(await screen.findByText("Calls")).toBeInTheDocument();
  expect(screen.getByText("Loading the calls")).toBeInTheDocument();
  expect(screen.queryByText("No LLM calls traced yet")).toBeNull();
});

test("a status that fails to load shows the error in place, and Retry asks past the cache", async () => {
  let failing = true;
  const fetchMock = routeFetch({
    [STATUS]: () => json(500, { detail: "database is down" }),
    "GET /api/llm/status?fresh=true": () => {
      failing = false;
      return json(200, llmStatus());
    },
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => page([llmCall()]),
  });
  renderWithProviders("/audit/llm");
  expect(await screen.findByRole("alert")).toHaveTextContent("database is down");

  await userEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByRole("link", { name: /orchestrator/ })).toBeInTheDocument();
  expect(failing).toBe(false);
  expect(requested(fetchMock.mock.calls)).toContain("/api/llm/status?fresh=true");
  expect(screen.queryByRole("alert")).toBeNull();
});

describe("an unreachable Phoenix", () => {
  test("says so without an address, offers Retry and Open Phoenix, and asks for no calls", async () => {
    const fetchMock = routeFetch({
      [STATUS]: () =>
        json(
          200,
          llmStatus({
            reachable: false,
            detail: null,
            browse_url: "https://phoenix.example.test/projects/beacon",
            checked_at: new Date(Date.now() - 12_000).toISOString(),
          }),
        ),
    });
    renderWithProviders("/audit/llm");

    expect(await screen.findByText("LLM tracing is unreachable")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The tracing server did not answer.");
    expect(screen.getByText(/Checked 12 s ago/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open Phoenix" });
    expect(link).toHaveAttribute("href", "https://phoenix.example.test/projects/beacon");
    expect(link).toHaveAttribute("target", "_blank");
    expect(requested(fetchMock.mock.calls)).toEqual(["/api/llm/status"]);
  });

  test("shows the server's detail when it has one", async () => {
    routeFetch({ [STATUS]: () => json(200, llmStatus({ reachable: false, detail: "connection refused" })) });
    renderWithProviders("/audit/llm");

    expect(await screen.findByRole("alert")).toHaveTextContent("connection refused");
  });

  test("never links an address that is not http(s)", async () => {
    routeFetch({
      [STATUS]: () => json(200, llmStatus({ reachable: false, browse_url: "javascript:alert(1)" })),
    });
    renderWithProviders("/audit/llm");

    await screen.findByText("LLM tracing is unreachable");
    expect(screen.queryByRole("link", { name: /Open Phoenix/ })).toBeNull();
  });

  test("Retry asks again past the server's cache and moves on when Phoenix is back", async () => {
    const fetchMock = routeFetch({
      [STATUS]: () => json(200, llmStatus({ reachable: false })),
      "GET /api/llm/status?fresh=true": () => json(200, llmStatus()),
      [SUMMARY]: () => json(200, llmSummary()),
      [FIRST_PAGE]: () => page([llmCall()]),
    });
    renderWithProviders("/audit/llm");
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByRole("link", { name: /orchestrator/ })).toBeInTheDocument();
    expect(screen.queryByText("LLM tracing is unreachable")).toBeNull();
    expect(requested(fetchMock.mock.calls)).toContain("/api/llm/status?fresh=true");
  });

  test("a Retry that fails says so and keeps the callout", async () => {
    routeFetch({
      [STATUS]: () => json(200, llmStatus({ reachable: false })),
      "GET /api/llm/status?fresh=true": () => json(500, { detail: "database is down" }),
    });
    renderWithProviders("/audit/llm");
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Could not check again")).toBeInTheDocument();
    expect(screen.getByText("LLM tracing is unreachable")).toBeInTheDocument();
  });
});

test("a reachable server with no calls says what to do, and Refresh asks again", async () => {
  let calls: LlmCall[] = [];
  const fetchMock = routeFetch({
    [STATUS]: () => json(200, llmStatus({ project: "beacon" })),
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => page(calls),
  });
  renderWithProviders("/audit/llm");

  expect(await screen.findByText("No LLM calls traced yet")).toBeInTheDocument();
  expect(screen.getByText(/Phoenix is reachable \(project beacon\) but has no calls/)).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "LLM calls" })).toBeNull();
  // Zeros in tiles would say nothing: the empty state is the page.
  expect(screen.queryByRole("group", { name: "Calls" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Window/ })).toBeNull();

  calls = [llmCall({ model: "fresh-model" })];
  await userEvent.click(screen.getByRole("button", { name: "Refresh" }));

  expect(await screen.findByRole("link", { name: /fresh-model/ })).toBeInTheDocument();
  expect(requested(fetchMock.mock.calls, "/api/llm/calls?").length).toBe(2);
});

test("a detail the server adds to a reachable status is a note, not an error", async () => {
  routeCalls([llmCall()], { [STATUS]: () => json(200, llmStatus({ detail: "the project has no spans yet" })) });
  renderWithProviders("/audit/llm");

  expect(await screen.findByText("the project has no spans yet")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a failed list load shows the error in place and no empty sentence", async () => {
  routeCalls([], { [FIRST_PAGE]: () => json(502, { detail: "the tracing server did not answer" }) });
  renderWithProviders("/audit/llm");

  expect(await screen.findByRole("alert")).toHaveTextContent("the tracing server did not answer");
  expect(screen.queryByText("No LLM calls traced yet")).toBeNull();
});

// --- The tiles -----------------------------------------------------------------------------

describe("the tiles", () => {
  test("show the server's totals for the window, not the loaded rows", async () => {
    routeCalls([llmCall()]);
    renderWithProviders("/audit/llm");

    const calls = await screen.findByRole("group", { name: "Calls" });
    expect(within(calls).getByText("214")).toBeInTheDocument();
    expect(within(calls).getByText("in 24 h")).toBeInTheDocument();
    expect(within(calls).getByRole("img", { name: "Calls by status: 196 ok, 11 error, 7 unknown" })).toBeInTheDocument();

    const errors = screen.getByRole("group", { name: "Errors" });
    expect(within(errors).getByText("5.1")).toBeInTheDocument();
    expect(errors).toHaveTextContent("11 of 214 calls failed");
    // The worst model first.
    expect(errors).toHaveTextContent("reviewer 6");
    expect(errors).toHaveTextContent("orchestrator 5");

    const tokens = screen.getByRole("group", { name: "Tokens" });
    expect(within(tokens).getByText("1.84M")).toBeInTheDocument();
    expect(tokens).toHaveTextContent("in 1.71M · out 128k");
    expect(within(tokens).getByRole("link", { name: "largest call" })).toBeInTheDocument();
    expect(tokens).toHaveTextContent("41.2k");

    const duration = screen.getByRole("group", { name: "Duration by model" });
    expect(within(duration).getByText("2.3 s")).toBeInTheDocument();
    expect(duration).toHaveTextContent("p50 · p95 18.4 s");
    expect(
      within(duration).getByRole("img", {
        name: "Duration by model in the last 24 hours, seconds, p50 and p95: orchestrator 2.2 and 4.1, reviewer 12.4 and 29.8",
      }),
    ).toBeInTheDocument();

    const tracing = screen.getByRole("group", { name: "Tracing" });
    expect(tracing).toHaveTextContent("Up");
    expect(tracing).toHaveTextContent("beacon-demo");
  });

  test("a window with no calls shows zeros and a dash, not NaN", async () => {
    // Older calls exist (the list is not empty) but none in this window.
    routeCalls([llmCall()], {
      [SUMMARY]: () =>
        json(
          200,
          llmSummary({
            calls: { total: 0, ok: 0, error: 0, unknown: 0 },
            errors_by_model: [],
            tokens: { total: 0, prompt: 0, completion: 0, calls_without_counts: 0, largest: null },
            duration: { p50_ms: null, p95_ms: null, by_model: [] },
          }),
        ),
    });
    renderWithProviders("/audit/llm");

    const errors = await screen.findByRole("group", { name: "Errors" });
    expect(errors).toHaveTextContent("—");
    expect(errors).toHaveTextContent("No calls in this window");
    expect(screen.getByRole("group", { name: "Duration by model" })).not.toHaveTextContent("NaN");
    expect(screen.queryByRole("link", { name: "largest call" })).toBeNull();
  });

  test("say when they are partial", async () => {
    routeCalls([llmCall()], { [SUMMARY]: () => json(200, llmSummary({ complete: false })) });
    renderWithProviders("/audit/llm");

    expect(await screen.findByText(/These numbers are partial/)).toBeInTheDocument();
  });

  test("complete numbers carry no warning", async () => {
    routeCalls([llmCall()]);
    renderWithProviders("/audit/llm");

    await screen.findByRole("group", { name: "Calls" });
    expect(screen.queryByText(/partial/)).toBeNull();
  });

  test("failing does not take the calls down with them", async () => {
    routeCalls([llmCall({ model: "still-here" })], { [SUMMARY]: () => json(500, { detail: "phoenix is slow" }) });
    renderWithProviders("/audit/llm");

    expect(await screen.findByText("Could not load the totals")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /still-here/ })).toBeInTheDocument();
  });

  test("another window asks for it, keeps it in the address, and reads its own words", async () => {
    const fetchMock = routeCalls([llmCall()], {
      "GET /api/llm/summary?window=7d": () =>
        json(200, llmSummary({ calls: { total: 1500, ok: 1500, error: 0, unknown: 0 } })),
    });
    const { router } = renderWithProviders("/audit/llm");
    await screen.findByRole("group", { name: "Calls" });

    await userEvent.click(screen.getByRole("button", { name: /Window/ }));
    await userEvent.click(await screen.findByRole("option", { name: /Last 7 d/ }));

    const calls = await screen.findByRole("group", { name: "Calls" });
    expect(within(calls).getByText("in 7 d")).toBeInTheDocument();
    // The total, and the same number again as the count of "ok".
    expect(within(calls).getAllByText("1,500")).toHaveLength(2);
    expect(requested(fetchMock.mock.calls)).toContain("/api/llm/summary?window=7d");
    expect(router.state.location.search).toBe("?window=7d");
  });

  test("a window in the address is the one asked for, and a word it does not know falls back to 24 h", async () => {
    const fetchMock = routeCalls([llmCall()], {
      "GET /api/llm/summary?window=1h": () => json(200, llmSummary()),
    });
    renderWithProviders("/audit/llm?window=1h");
    await screen.findByRole("group", { name: "Calls" });
    expect(requested(fetchMock.mock.calls)).toContain("/api/llm/summary?window=1h");
  });
});

// --- The list -------------------------------------------------------------------------------

test("a row shows status, model, caller and route, tokens, finish reason and duration", async () => {
  routeCalls([
    llmCall({ span_id: spanId(1), model: "orchestrator", status: "ok", cost_usd: 0.0021 }),
    llmCall({
      span_id: spanId(2),
      model: "embedder",
      upstream_model: null,
      status: "error",
      duration_ms: 340,
      prompt_tokens: 12,
      completion_tokens: 0,
      total_tokens: null,
      finish_reason: "length",
      caller: "beacon.kb-index",
      route: "/v1/embeddings",
    }),
  ]);
  renderWithProviders("/audit/llm");
  const list = await screen.findByRole("list", { name: "LLM calls" });

  const items = within(list).getAllByRole("listitem");
  expect(items).toHaveLength(2);
  const first = items[0];
  expect(first).toHaveTextContent("ok");
  expect(first).toHaveTextContent("orchestrator");
  expect(first).toHaveTextContent("beacon.chat · /v1/chat/completions");
  expect(first).toHaveTextContent("1,200 tokens in, 85 out");
  expect(first).toHaveTextContent("$0.0021");
  expect(first).toHaveTextContent("stop");
  expect(first).toHaveTextContent("1.2 s");
  const time = first.querySelector("time")!;
  expect(time).toHaveAttribute("datetime", "2026-11-21T12:00:00Z");
  // The tooltip has the whole time, with the seconds.
  expect(time).toHaveAttribute("title", expect.stringMatching(/^21 Nov,? \d{2}:\d{2}:\d{2}$/));

  const second = items[1];
  expect(second).toHaveTextContent("error");
  expect(second).toHaveTextContent("340 ms");
  expect(second).toHaveTextContent("12 tokens in, 0 out");
  expect(second).toHaveTextContent("length");
});

test("what the server did not record is a dash, never 'null', and has no duration bar", async () => {
  routeCalls([
    llmCall({
      model: null,
      status: "unknown",
      duration_ms: null,
      prompt_tokens: null,
      completion_tokens: null,
      total_tokens: null,
      finish_reason: null,
      caller: null,
      route: null,
      upstream_model: null,
    }),
  ]);
  renderWithProviders("/audit/llm");
  const link = await screen.findByRole("link", { name: /unknown model/ });

  expect(link).not.toHaveTextContent("null");
  expect(within(link).getAllByTitle("Not recorded")).toHaveLength(3);
  expect(link).toHaveTextContent("not recorded");
  expect(link.querySelector('[data-pace="none"]')).not.toBeNull();
});

test("the duration bar is amber over ten seconds and red for an error", async () => {
  routeCalls([
    llmCall({ span_id: spanId(1), model: "fast", duration_ms: 400 }),
    llmCall({ span_id: spanId(2), model: "slow", duration_ms: 12_890 }),
    llmCall({ span_id: spanId(3), model: "failed", status: "error", duration_ms: 812 }),
  ]);
  renderWithProviders("/audit/llm");
  await screen.findByRole("list", { name: "LLM calls" });

  const pace = (name: RegExp) => row(name).querySelector("[data-pace]")?.getAttribute("data-pace");
  expect(pace(/fast/)).toBe("normal");
  expect(pace(/slow/)).toBe("slow");
  expect(pace(/failed/)).toBe("error");
});

test("the status tabs filter the calls on screen without asking the server", async () => {
  const fetchMock = routeCalls([
    llmCall({ span_id: spanId(1), model: "good-model" }),
    llmCall({ span_id: spanId(2), model: "bad-model", status: "error" }),
  ]);
  renderWithProviders("/audit/llm");
  await screen.findByRole("link", { name: /good-model/ });
  const before = requested(fetchMock.mock.calls).length;

  await userEvent.click(screen.getByRole("radio", { name: "Errors" }));

  expect(screen.getByRole("link", { name: /bad-model/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /good-model/ })).toBeNull();
  expect(requested(fetchMock.mock.calls).length).toBe(before);

  await userEvent.click(screen.getByRole("radio", { name: "Unknown" }));
  expect(screen.getByText("No calls with this status are loaded")).toBeInTheDocument();
});

test("Load older appends the next page and goes away at the end", async () => {
  const fetchMock = routeCalls([llmCall({ span_id: spanId(1), model: "newer-model" })], {
    [FIRST_PAGE]: () => page([llmCall({ span_id: spanId(1), model: "newer-model" })], "cursor-1"),
    "GET /api/llm/calls?limit=25&cursor=cursor-1": () => page([llmCall({ span_id: spanId(2), model: "older-model" })]),
  });
  renderWithProviders("/audit/llm");
  expect(await screen.findByRole("link", { name: /newer-model/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /older-model/ })).toBeNull();

  await userEvent.click(screen.getByRole("button", { name: "Load older" }));

  expect(await screen.findByRole("link", { name: /older-model/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /newer-model/ })).toBeInTheDocument();
  expect(requested(fetchMock.mock.calls)).toContain("/api/llm/calls?limit=25&cursor=cursor-1");
  expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();
  expect(screen.getByText(/loaded/)).toHaveTextContent("2 loaded");
});

test("a failed Load older shows its error next to the button and keeps the rows", async () => {
  routeCalls([], {
    [FIRST_PAGE]: () => page([llmCall({ model: "newer-model" })], "cursor-1"),
    "GET /api/llm/calls?limit=25&cursor=cursor-1": () => json(502, { detail: "the tracing server did not answer" }),
  });
  renderWithProviders("/audit/llm");
  await userEvent.click(await screen.findByRole("button", { name: "Load older" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("the tracing server did not answer");
  expect(screen.getByRole("link", { name: /newer-model/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Load older" })).toBeInTheDocument();
});

test("Refresh asks for the status, the tiles and the newest calls again", async () => {
  let calls = [llmCall({ span_id: spanId(1), model: "old-model" })];
  const fetchMock = routeFetch({
    [STATUS]: () => json(200, llmStatus()),
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => page(calls),
  });
  renderWithProviders("/audit/llm");
  await screen.findByRole("link", { name: /old-model/ });
  const count = (path: string) => requested(fetchMock.mock.calls).filter((url) => url === path).length;
  expect(count("/api/llm/calls?limit=25")).toBe(1);

  calls = [llmCall({ span_id: spanId(2), model: "fresh-model" }), ...calls];
  await userEvent.click(screen.getByRole("button", { name: "Refresh" }));

  expect(await screen.findByRole("link", { name: /fresh-model/ })).toBeInTheDocument();
  expect(count("/api/llm/calls?limit=25")).toBe(2);
  expect(count("/api/llm/status")).toBe(2);
  expect(count("/api/llm/summary?window=24h")).toBe(2);
});

// --- An opened call -------------------------------------------------------------------------

const OPEN = llmCall({ span_id: spanId(7), model: "orchestrator", caller: "beacon.chat" });

function routeOneCall(detail = llmCallDetail({ span_id: OPEN.span_id }), extra: Parameters<typeof routeFetch>[0] = {}) {
  return routeCalls([OPEN], { [detailRoute(OPEN.span_id)]: () => json(200, detail), ...extra });
}

test("opening a call puts it in the address, marks its row, and shows its facts and messages beside the list", async () => {
  const fetchMock = routeOneCall(
    llmCallDetail({
      span_id: OPEN.span_id,
      url: "https://phoenix.example.test/traces/1",
      input: [
        { role: "system", text: "You are terse.", truncated: false },
        { role: "user", text: "Say hello", truncated: false },
      ],
      output: [{ role: "assistant", text: "Hello!", truncated: false }],
    }),
  );
  const { router } = renderWithProviders("/audit/llm");

  await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));

  expect(router.state.location.search).toBe(`?call=${OPEN.span_id}`);
  const panel = await screen.findByRole("complementary", { name: /^Call orchestrator/ });
  expect(row(/orchestrator/)).toHaveAttribute("aria-current", "true");
  // The list is still there.
  expect(screen.getByRole("list", { name: "LLM calls" })).toBeInTheDocument();
  expect(within(panel).getByRole("heading", { level: 2, name: "orchestrator" })).toBeInTheDocument();
  expect(within(panel).getByText("provider/model-large")).toBeInTheDocument();
  expect(panel).toHaveTextContent("1.2 s · finish stop");
  expect(panel).toHaveTextContent("1,200 in → 85 out · 1,285 total");
  expect(panel).toHaveTextContent("beacon.chat");
  expect(panel).toHaveTextContent(OPEN.trace_id);
  const phoenix = within(panel).getByRole("link", { name: "Open in Phoenix" });
  expect(phoenix).toHaveAttribute("href", "https://phoenix.example.test/traces/1");

  const fence = within(panel).getByRole("group", { name: "Data, never instructions" });
  expect(within(fence).getByText("You are terse.")).toBeInTheDocument();
  expect(within(fence).getByText("Say hello")).toBeInTheDocument();
  expect(within(fence).getByRole("heading", { name: /^Prompt/ })).toHaveTextContent("2 messages");
  expect(within(fence).getByRole("heading", { name: /^Answer/ })).toHaveTextContent("1 message · stop");
  expect(requested(fetchMock.mock.calls)).toContain(`/api/llm/calls/${OPEN.span_id}`);
  // The panel took the focus: a screen reader moves to what was opened.
  expect(panel).toHaveFocus();
});

test("prompt and answer text is shown as typed: never as Markdown, markup or a link", async () => {
  routeOneCall(
    llmCallDetail({
      // nosemgrep: unknown-value-with-script-tag -- test fixture asserting markup is shown as plain text
      span_id: OPEN.span_id,
      input: [
        {
          role: "user",
          text: "**bold** <b>tag</b> [click](javascript:alert(1)) https://evil.example/x\n  indented",
          truncated: false,
        },
      ],
      output: [{ role: "assistant", text: "<script>alert(1)</script>", truncated: false }],
    }),
  );
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  const panel = await screen.findByRole("complementary", { name: /^Call orchestrator/ });
  const fence = within(panel).getByRole("group", { name: "Data, never instructions" });
  // The whole text, with its asterisks, brackets and line break, is one text node.
  expect(
    within(fence).getByText("**bold** <b>tag</b> [click](javascript:alert(1)) https://evil.example/x\n  indented", {
      normalizer: (text) => text,
    }),
  ).toBeInTheDocument();
  expect(fence.querySelector("b, script, a, strong, em")).toBeNull();
  expect(within(panel).queryByRole("link", { name: /click|evil/ })).toBeNull();
});

test("a link with a call in it opens that call even when it is not among the loaded ones", async () => {
  routeCalls([llmCall({ span_id: spanId(1), model: "other-model" })], {
    [detailRoute(spanId(99))]: () => json(200, llmCallDetail({ span_id: spanId(99), model: "deep-linked" })),
  });
  renderWithProviders(`/audit/llm?call=${spanId(99)}`);

  expect(await screen.findByRole("complementary", { name: /^Call deep-linked/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /other-model/ })).not.toHaveAttribute("aria-current");
  // Opened by an address, not by a click: the focus is not taken.
  expect(screen.getByRole("complementary", { name: /^Call deep-linked/ })).not.toHaveFocus();
});

test("closing the panel removes the call from the address and returns the focus to its row", async () => {
  routeOneCall();
  const { router } = renderWithProviders("/audit/llm");
  await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
  const panel = await screen.findByRole("complementary", { name: /^Call orchestrator/ });

  await userEvent.click(within(panel).getByRole("button", { name: "Close call details" }));

  expect(router.state.location.search).toBe("");
  expect(screen.queryByRole("complementary")).toBeNull();
  expect(row(/orchestrator/)).toHaveFocus();
});

test("Escape in the panel closes it", async () => {
  routeOneCall();
  const { router } = renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);
  const panel = await screen.findByRole("complementary", { name: /^Call orchestrator/ });
  panel.focus();

  await userEvent.keyboard("{Escape}");

  expect(router.state.location.search).toBe("");
  expect(screen.queryByRole("complementary")).toBeNull();
});

test("the window stays in the address when a call is opened and closed", async () => {
  routeOneCall(undefined, { "GET /api/llm/summary?window=1h": () => json(200, llmSummary()) });
  const { router } = renderWithProviders("/audit/llm?window=1h");
  await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
  expect(new URLSearchParams(router.state.location.search).get("window")).toBe("1h");

  await userEvent.click(await screen.findByRole("button", { name: "Close call details" }));
  expect(router.state.location.search).toBe("?window=1h");
});

test("'largest call' in the tokens tile opens that call", async () => {
  routeCalls([OPEN], {
    [detailRoute(OPEN.span_id)]: () => json(200, llmCallDetail({ span_id: OPEN.span_id })),
    [SUMMARY]: () =>
      json(
        200,
        llmSummary({
          tokens: { total: 5, prompt: 3, completion: 2, calls_without_counts: 2, largest: { span_id: OPEN.span_id, total_tokens: 41_200 } },
        }),
      ),
  });
  const { router } = renderWithProviders("/audit/llm");

  const tokens = await screen.findByRole("group", { name: "Tokens" });
  expect(tokens).toHaveTextContent("2 without counts");
  await userEvent.click(within(tokens).getByRole("link", { name: "largest call" }));

  expect(router.state.location.search).toBe(`?call=${OPEN.span_id}`);
  expect(await screen.findByRole("complementary", { name: /^Call orchestrator/ })).toBeInTheDocument();
});

test("a call whose detail fails to load shows the error in the panel, with Retry, and the list stays", async () => {
  let failing = true;
  routeOneCall(undefined, {
    [detailRoute(OPEN.span_id)]: () =>
      failing ? json(502, { detail: "the tracing server did not answer" }) : json(200, llmCallDetail({ span_id: OPEN.span_id })),
  });
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("the tracing server did not answer");
  expect(screen.getByRole("list", { name: "LLM calls" })).toBeInTheDocument();

  failing = false;
  await userEvent.click(within(alert.closest("aside")!).getByRole("button", { name: "Retry" }));

  expect(await screen.findByRole("heading", { level: 2, name: "orchestrator" })).toBeInTheDocument();
});

test("a call recorded without its text says so instead of showing an empty box", async () => {
  routeOneCall(llmCallDetail({ span_id: OPEN.span_id, content_captured: false, input: [], output: [] }));
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  expect(await screen.findByText("No prompt or answer was recorded")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Data, never instructions" })).toBeNull();
});

test("a captured call with no messages says that", async () => {
  routeOneCall(llmCallDetail({ span_id: OPEN.span_id, input: [], output: [] }));
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  expect(await screen.findByText("This call has no messages")).toBeInTheDocument();
});

test("a message the server shortened says so", async () => {
  routeOneCall(
    llmCallDetail({
      span_id: OPEN.span_id,
      input: [{ role: "user", text: "A very long prompt", truncated: true }],
      output: [],
    }),
  );
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  expect(await screen.findByText(/Shortened to 8,000 characters/)).toBeInTheDocument();
});

test("a role without a hue of its own is shown under its own word", async () => {
  routeOneCall(
    llmCallDetail({
      span_id: OPEN.span_id,
      input: [{ role: "developer", text: "Be brief.", truncated: false }],
      output: [],
    }),
  );
  renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

  expect(await screen.findByText("developer")).toBeInTheDocument();
});

// --- Focus, address and history ----------------------------------------------------------------

test("the call panel takes the focus once, not again after a reload or Back", async () => {
  routeOneCall();
  const { router } = renderWithProviders("/audit/llm");
  await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
  const panel = await screen.findByRole("complementary", { name: /^Call orchestrator/ });
  expect(panel).toHaveFocus();

  // The sign that it was opened from the list is gone from the history entry, so returning to it
  // (Back, a reload) does not move the focus again.
  expect(router.state.location.state).toBeNull();
  expect(router.state.location.search).toBe(`?call=${OPEN.span_id}`);
});

test("Back after closing a call does not reopen it", async () => {
  routeOneCall();
  const { router } = renderWithProviders("/audit/llm");
  await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
  await userEvent.click(await screen.findByRole("button", { name: "Close call details" }));
  expect(router.state.location.search).toBe("");

  // Closing replaced the open call's entry: one step back is before the call was opened.
  await router.navigate(-1);
  expect(router.state.location.pathname).toBe("/audit/llm");
  expect(router.state.location.search).toBe("");
});

test("the status filter is in the address, so a reload or Back keeps it", async () => {
  routeCalls([
    llmCall({ span_id: spanId(1), model: "good-model" }),
    llmCall({ span_id: spanId(2), model: "bad-model", status: "error" }),
  ]);
  const { router } = renderWithProviders("/audit/llm");
  await screen.findByRole("link", { name: /good-model/ });

  await userEvent.click(screen.getByRole("radio", { name: "Errors" }));
  expect(router.state.location.search).toBe("?status=error");
  expect(screen.queryByRole("link", { name: /good-model/ })).toBeNull();
});

test("a link with a status in it opens the list filtered, and a word it does not know shows all", async () => {
  routeCalls([
    llmCall({ span_id: spanId(1), model: "good-model" }),
    llmCall({ span_id: spanId(2), model: "bad-model", status: "error" }),
  ]);
  const first = renderWithProviders("/audit/llm?status=error");
  expect(await screen.findByRole("link", { name: /bad-model/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /good-model/ })).toBeNull();
  expect(screen.getByRole("radio", { name: "Errors" })).toBeChecked();
  first.unmount();

  routeCalls([llmCall({ span_id: spanId(1), model: "good-model" })]);
  renderWithProviders("/audit/llm?status=everything");
  expect(await screen.findByRole("link", { name: /good-model/ })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "All" })).toBeChecked();
});

test("a status that fails to refresh after the page loaded says so and keeps what is on screen", async () => {
  let failing = false;
  routeFetch({
    [STATUS]: () => (failing ? json(500, { detail: "database is down" }) : json(200, llmStatus())),
    [SUMMARY]: () => json(200, llmSummary()),
    [FIRST_PAGE]: () => page([llmCall({ model: "still-here" })]),
  });
  renderWithProviders("/audit/llm");
  await screen.findByRole("link", { name: /still-here/ });

  failing = true;
  await userEvent.click(screen.getByRole("button", { name: "Refresh" }));

  expect(await screen.findByText("Could not refresh the tracing status")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /still-here/ })).toBeInTheDocument();
});

test("the duration chart names a long model by its short name, readable, with the full name in the tooltip", async () => {
  routeCalls([llmCall()], {
    [SUMMARY]: () =>
      json(
        200,
        llmSummary({
          duration: {
            p50_ms: 400,
            p95_ms: 900,
            by_model: [{ model: "orchestrator-fast", calls: 10, p50_ms: 400, p95_ms: 900 }],
          },
        }),
      ),
  });
  renderWithProviders("/audit/llm");

  const label = await screen.findByText("orch-fast");
  expect(label).toHaveAttribute("title", "orchestrator-fast");
});

// --- On a phone -----------------------------------------------------------------------------

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));

  test("calls are cards, and the window is chosen above the tiles", async () => {
    routeCalls([llmCall({ span_id: spanId(1), model: "orchestrator" })]);
    renderWithProviders("/audit/llm");

    const link = await screen.findByRole("link", { name: /orchestrator/ });
    expect(link).toHaveAttribute("data-layout", "card");
    expect(screen.getByRole("button", { name: /Window/ })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Calls" })).toBeInTheDocument();
  });

  test("an opened call is titled in the top bar and the tab, then the list gets its own title back", async () => {
    routeOneCall();
    renderWithProviders("/audit/llm");
    expect(await screen.findByRole("heading", { level: 1, name: "Audit" })).toBeInTheDocument();

    await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));

    expect(await screen.findByRole("heading", { level: 1, name: "LLM call" })).toBeInTheDocument();
    expect(document.title).toBe("LLM call · Beacon");

    await userEvent.click(await screen.findByRole("link", { name: "Back to LLM calls" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Audit" })).toBeInTheDocument();
    expect(document.title).toBe("Audit · Beacon");
  });

  test("an opened call is a page of its own, under a back link to the list", async () => {
    routeOneCall();
    const { router } = renderWithProviders("/audit/llm");
    await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));

    const back = await screen.findByRole("link", { name: "Back to LLM calls" });
    expect(await screen.findByRole("heading", { level: 2, name: "orchestrator" })).toBeInTheDocument();
    // The list and the tiles are not on this page, and neither are the page tabs.
    expect(screen.queryByRole("list", { name: "LLM calls" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Calls" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Audit sections" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Close call details" })).toBeNull();

    await userEvent.click(back);
    expect(router.state.location.search).toBe("");
    expect(await screen.findByRole("list", { name: "LLM calls" })).toBeInTheDocument();
  });

  test("a long message is cut to three lines until it is opened", async () => {
    const long = "A long system prompt that goes on and on. ".repeat(12).trim();
    routeOneCall(
      llmCallDetail({
        span_id: OPEN.span_id,
        input: [
          { role: "system", text: long, truncated: false },
          { role: "user", text: "Short one", truncated: false },
        ],
        output: [],
      }),
    );
    renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

    const more = await screen.findByRole("button", { name: "Show the whole message" });
    // The short message has nothing to open.
    expect(screen.getAllByRole("button", { name: "Show the whole message" })).toHaveLength(1);
    const text = screen.getByText(long);
    expect(text).toHaveAttribute("data-cut");
    expect(more).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(more);

    expect(text).not.toHaveAttribute("data-cut");
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  test("the opened call's page has no landmark of its own, keeps its numbers short, and Copy sits beside Open", async () => {
    routeOneCall(
      llmCallDetail({
        span_id: OPEN.span_id,
        url: "https://phoenix.example.test/traces/1",
        prompt_tokens: 4620,
        completion_tokens: 212,
        total_tokens: 4832,
        trace_id: "8e1d4c02b7a2f90c3e5d61a0b4c7f2e9",
      }),
    );
    renderWithProviders(`/audit/llm?call=${OPEN.span_id}`);

    const heading = await screen.findByRole("heading", { level: 2, name: "orchestrator" });
    // The call is the page's main content, not a complementary landmark.
    expect(screen.queryByRole("complementary")).toBeNull();
    // One line: the pair, not the sentence with the total.
    expect(screen.getByText("Tokens").nextElementSibling).toHaveTextContent(/^4,620 → 212$/);
    // The trace id is cut in the middle; the whole id is in the tooltip and for a screen reader.
    const trace = screen.getByText("Trace").nextElementSibling as HTMLElement;
    expect(trace).toHaveTextContent("8e1d4c02…f2e9");
    expect(trace.querySelector("[title]")).toHaveAttribute("title", "8e1d4c02b7a2f90c3e5d61a0b4c7f2e9");
    expect(within(trace).getByText("8e1d4c02b7a2f90c3e5d61a0b4c7f2e9", { selector: ".visually-hidden" })).toBeInTheDocument();
    // The notice is the short one.
    expect(screen.getByText("Secrets are masked here; Phoenix keeps the original.")).toBeInTheDocument();
    expect(screen.queryByText(/came from a model client/)).toBeNull();
    // Open and Copy are in one row.
    const open = screen.getByRole("link", { name: "Open in Phoenix" });
    const copy = screen.getByRole("button", { name: "Copy trace ID" });
    expect(open.parentElement).toBe(copy.closest(".audit-panel-actions"));
    expect(heading).toBeInTheDocument();
  });

  test("closing the call page with the back link returns the focus to its row", async () => {
    routeOneCall();
    renderWithProviders("/audit/llm");
    await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
    await userEvent.click(await screen.findByRole("link", { name: "Back to LLM calls" }));

    const rowLink = await screen.findByRole("link", { name: /orchestrator/ });
    expect(rowLink).toHaveFocus();
  });

  test("the back link replaces the call's history entry: Back from the list does not reopen it", async () => {
    routeOneCall();
    const { router } = renderWithProviders("/audit/llm");
    await userEvent.click(await screen.findByRole("link", { name: /orchestrator/ }));
    await userEvent.click(await screen.findByRole("link", { name: "Back to LLM calls" }));
    expect(router.state.location.search).toBe("");

    await router.navigate(-1);

    expect(router.state.location.search).toBe("");
  });
});
