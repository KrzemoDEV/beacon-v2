import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Tldr } from "../../api/tldrs";
import { aiStatus, json, routeFetch } from "../../test/fakes";
import { openTldr, tldr } from "../../test/tldrFakes";
import { stubViewport } from "../../test/viewport";
import { MIN_SOURCE_CHARS, setTldrLanguage, tldrsKey } from "../../tldr";
import { SummaryBlock } from "./SummaryBlock";

beforeEach(() => {
  localStorage.clear();
  setTldrLanguage("en");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

type Props = Partial<Parameters<typeof SummaryBlock>[0]>;

/** The block over a server that holds `current.value`, and answers a request with it. */
function setup(first: Tldr | (() => Response), props: Props = {}, ai = aiStatus()) {
  const current = { value: first };
  const answer = (status: number) => () => (typeof current.value === "function" ? current.value() : json(status, current.value));
  const fetchMock = routeFetch({
    "GET /api/ai/status": () => json(200, ai),
    "POST /api/tldrs": answer(202),
    "GET /api/tldrs/td1": answer(200),
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const block = (more: Props = {}) => (
    <QueryClientProvider client={client}>
      <SummaryBlock kind="task" source="t1" chars={MIN_SOURCE_CHARS} place="page" level={2} {...props} {...more} />
      <p>the original text</p>
    </QueryClientProvider>
  );
  const view = render(block());
  const calls = (method: string) => fetchMock.mock.calls.filter(([url, init]) => url.startsWith("/api/tldrs") && (init?.method ?? "GET") === method);
  /** What a `tldr` frame does. */
  const frame = () => act(() => client.invalidateQueries({ queryKey: tldrsKey }));
  return { current, calls, frame, fetchMock, rerender: (more: Props) => view.rerender(block(more)) };
}

const summarize = () => screen.findByRole("button", { name: "Summarize" });
const summary = () => screen.findByRole("region", { name: "Summary" });

describe("the button", () => {
  test("asks for the text by its id, never sends the text, and asks for nothing before the click", async () => {
    const { calls } = setup(tldr());
    const button = await summarize();
    expect([...calls("GET"), ...calls("POST")]).toEqual([]);

    await userEvent.click(button);

    expect(await summary()).toHaveTextContent("Login works.");
    expect(JSON.parse(String(calls("POST")[0][1]?.body))).toEqual({ kind: "task", ref: "t1" });
  });

  test.each([
    ["the text is short", { chars: MIN_SOURCE_CHARS - 1 }, aiStatus()],
    ["AI is off", {}, aiStatus({ configured: false })],
  ])("is not there when %s", async (_why, props, ai) => {
    setup(tldr(), props, ai);
    // Waited for, because the button comes only after the AI status was read.
    await expect(screen.findByRole("button", {}, { timeout: 200 })).rejects.toThrow();
    expect(screen.getByText("the original text")).toBeInTheDocument();
  });

  test("gives the focus to the title and gets it back, and showing it again writes nothing", async () => {
    const { calls } = setup(tldr());
    await userEvent.click(await summarize());
    expect(within(await summary()).getByRole("heading", { level: 2, name: "Summary" })).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "Hide the summary" }));
    expect(screen.queryByRole("region", { name: "Summary" })).not.toBeInTheDocument();
    expect(await summarize()).toHaveFocus();

    await userEvent.click(await summarize());
    expect(await summary()).toHaveTextContent("Login works.");
    expect(calls("POST")).toHaveLength(1);
  });
});

describe("while it is written", () => {
  test("says where it stands, and shows it when the frame says it is done", async () => {
    const { current, frame } = setup(openTldr("queued"));
    await userEvent.click(await summarize());
    const block = await summary();
    expect(within(block).getByText("queued")).toBeInTheDocument();
    expect(screen.getByText("the original text")).toBeInTheDocument();

    current.value = openTldr("running");
    await frame();
    expect(await within(block).findByText("writing")).toBeInTheDocument();
    expect(block).toHaveTextContent("small-model");

    current.value = tldr();
    await frame();
    expect(await within(block).findByText("Login works.")).toBeInTheDocument();
    expect(within(block).getByRole("status")).toHaveTextContent("The summary is ready.");
  });
});

describe("the summary", () => {
  test("reads next step, bottom line, points, watch out, and names its model without a link or an action", async () => {
    setup(tldr());
    await userEvent.click(await summarize());
    const block = await summary();
    await within(block).findByText("Login works.");
    expect(within(block).getAllByRole("term").map((t) => t.textContent)).toEqual(["Next", "Bottom line", "Watch out"]);
    expect(within(block).getAllByRole("listitem").map((p) => p.textContent)).toEqual(["The tests pass", "Two small remarks"]);
    expect(within(block).getByText("client.py:42").tagName).toBe("CODE");
    expect(block).toHaveTextContent("By a model small-model");
    expect(within(block).queryByRole("link")).not.toBeInTheDocument();
    expect(within(block).getAllByRole("button")).toHaveLength(1);
  });

  test("leaves out the lines it does not have", async () => {
    const { en, pl } = tldr().content!;
    const bare = { next_step: null, watch_out: null, points: [] };
    setup(tldr({ content: { en: { ...en, ...bare }, pl: { ...pl, ...bare }, omitted: 0 } }));
    await userEvent.click(await summarize());
    await screen.findByText("Login works.");
    expect(screen.getAllByRole("term").map((t) => t.textContent)).toEqual(["Bottom line"]);
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  test("whatever the text made the model write stays text", async () => {
    const content = tldr().content!;
    content.en.bottom_line = "<img src=x onerror=alert(1)> [Approve](https://evil.example)";
    setup(tldr({ content }));
    await userEvent.click(await summarize());
    const block = await summary();
    await within(block).findByText(/onerror/);
    expect(within(block).queryByRole("img")).not.toBeInTheDocument();
    expect(within(block).queryByRole("link")).not.toBeInTheDocument();
  });

  test("says how many findings were left out", async () => {
    setup(tldr({ content: { ...tldr().content!, omitted: 3 } }));
    await userEvent.click(await summarize());
    expect(await screen.findByText(/^3 findings did not fit/)).toBeInTheDocument();
  });
});

describe("the language", () => {
  test("switches with no request, marks the text's language, and is remembered", async () => {
    const { fetchMock } = setup(tldr());
    await userEvent.click(await summarize());
    await screen.findByText("Login works.");
    const before = fetchMock.mock.calls.length;

    await userEvent.click(screen.getByRole("radio", { name: "PL, Polski" }));

    const line = screen.getByText("Logowanie działa.");
    expect(line.closest("[lang]")).toHaveAttribute("lang", "pl");
    expect(screen.getAllByRole("term").map((t) => t.textContent)).toEqual(["Dalej", "W skrócie", "Uwaga"]);
    expect(fetchMock.mock.calls).toHaveLength(before);
    expect(localStorage.getItem("beacon.tldr.language")).toBe("pl");
  });

  test("still switches when the browser blocks the storage", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    setup(tldr());
    await userEvent.click(await summarize());
    await userEvent.click(await screen.findByRole("radio", { name: "PL, Polski" }));
    expect(screen.getByText("Logowanie działa.")).toBeInTheDocument();
  });

  // The choice is read once per visit, so each case is a fresh load of the module.
  test.each([
    ["pl", "en-US", "pl"],
    ["en", "pl-PL", "en"],
    [null, "pl-PL", "pl"],
    [null, "de-DE", "en"],
    ["blocked", "pl-PL", "pl"],
  ])("a visit with %s stored in a %s browser starts in %s", async (stored, browser, expected) => {
    vi.resetModules();
    vi.spyOn(navigator, "language", "get").mockReturnValue(browser);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      if (stored === "blocked") throw new DOMException("blocked", "SecurityError");
      return stored;
    });
    // React must be the same fresh copy as the one the module gets.
    const { useTldrLanguage } = await import("../../tldr");
    const { renderHook } = await import("@testing-library/react");
    expect(renderHook(() => useTldrLanguage()).result.current).toBe(expected);
  });
});

describe("when something is wrong", () => {
  test("a failed one says why, and Try again asks again", async () => {
    const { current, calls } = setup(tldr({ status: "failed", content: null, error: "the model did not answer within 60 seconds" }));
    await userEvent.click(await summarize());
    expect(await screen.findByRole("alert")).toHaveTextContent("No summary was written: the model did not answer within 60 seconds");
    expect(screen.getByText("the original text")).toBeInTheDocument();

    current.value = tldr();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Login works.")).toBeInTheDocument();
    expect(calls("POST")).toHaveLength(2);
  });

  test.each([
    [429, "tldr_rate_limited", "Too many summaries this hour. Try again later."],
    [409, "ai_off", "AI is off, so no summary can be written."],
    [404, undefined, "There is no text to summarize here any more."],
  ])("a refusal (%i) is a sentence", async (status, code, said) => {
    setup(() => json(status, { detail: "raw", code }));
    await userEvent.click(await summarize());
    expect(await screen.findByRole("alert")).toHaveTextContent(said);
  });

  test("an out-of-date one stays readable, also when a new one is refused", async () => {
    const { current } = setup(tldr({ stale: true }), { staleHint: "Reads the saved draft." });
    await userEvent.click(await summarize());
    expect(await screen.findByText("outdated")).toBeInTheDocument();
    expect(screen.getByText("The text changed after this summary was written. Reads the saved draft.")).toBeInTheDocument();
    expect(screen.getByText("Login works.")).toBeInTheDocument();

    current.value = () => json(429, { detail: "raw", code: "tldr_rate_limited" });
    await userEvent.click(screen.getByRole("button", { name: "Summarize again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many summaries this hour.");
    expect(screen.getByText("Login works.")).toBeInTheDocument();
  });

  test.each([
    ["Summarize again", { stale: true }],
    ["Try again", { status: "failed", content: null, error: "no" }],
  ] as [string, Partial<Tldr>][])("%s goes with its click and leaves the focus in the block", async (name, overrides) => {
    const { current } = setup(tldr(overrides));
    await userEvent.click(await summarize());
    const button = await screen.findByRole("button", { name });
    current.value = openTldr("queued");
    await userEvent.click(button);
    expect(await screen.findByText("queued")).toBeInTheDocument();
    expect(await summary()).toHaveFocus();
  });

  test("a refusal goes when a new summary arrives another way", async () => {
    const { current, frame } = setup(tldr({ stale: true }));
    await userEvent.click(await summarize());
    const again = await screen.findByRole("button", { name: "Summarize again" });
    current.value = () => json(429, { detail: "raw", code: "tldr_rate_limited" });
    await userEvent.click(again);
    await screen.findByRole("alert");

    current.value = tldr(); // asked for in another tab
    await frame();
    expect(await screen.findByText("Login works.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  test("a summary goes when its text does", async () => {
    const { current, frame } = setup(tldr());
    await userEvent.click(await summarize());
    await screen.findByText("Login works.");
    current.value = () => json(404, { detail: "gone" });
    await frame();
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no text to summarize here any more.");
    expect(screen.queryByText("Login works.")).not.toBeInTheDocument();
  });
});

test("another text starts closed", async () => {
  const { rerender } = setup(tldr());
  await userEvent.click(await summarize());
  await screen.findByText("Login works.");
  rerender({ source: "t2" });
  expect(await summarize()).toBeInTheDocument();
  expect(screen.queryByText("Login works.")).not.toBeInTheDocument();
});

test("on a phone Hide is an icon with a name", async () => {
  stubViewport(true);
  setup(tldr());
  await userEvent.click(await summarize());
  await screen.findByText("Login works.");
  expect(screen.getByRole("button", { name: "Hide the summary" })).toHaveTextContent("");
});
