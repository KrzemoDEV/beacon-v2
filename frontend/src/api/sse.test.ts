import { afterEach, vi } from "vitest";
import { ApiError } from "./client";
import { openSse, parseBlock, postSse, readSse, type SseEvent } from "./sse";

afterEach(() => vi.unstubAllGlobals());

/** A body that arrives in exactly these pieces. */
function streamOf(...pieces: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) controller.enqueue(encoder.encode(piece));
      controller.close();
    },
  });
}

async function collect(body: ReadableStream<Uint8Array>): Promise<SseEvent[]> {
  const events: SseEvent[] = [];
  for await (const event of readSse(body)) events.push(event);
  return events;
}

test("parses event names and JSON data", () => {
  expect(parseBlock('event: delta\ndata: {"text":"hi"}')).toEqual({
    event: "delta",
    data: { text: "hi" },
  });
});

test("joins multi-line data and skips comments", () => {
  expect(parseBlock(": keep-alive\nevent: note\ndata: one\ndata: two")).toEqual({
    event: "note",
    data: "one\ntwo",
  });
  expect(parseBlock("retry: 3000")).toBeNull();
});

test("an event keeps its id, also when it is split across reads", async () => {
  const events = await collect(streamOf('id: 4\nevent: a\ndata: 1\n\ni', 'd: 5\nevent: b\ndata: 2\n\n'));
  expect(events.map((e) => [e.id, e.event])).toEqual([
    ["4", "a"],
    ["5", "b"],
  ]);
});

test("openSse sends where to go on from, and says when nothing is left", async () => {
  const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(new Response(null, { status: 204 })));
  vi.stubGlobal("fetch", fetchMock);
  const { signal } = new AbortController();
  expect(await openSse("/x", null, signal)).toBeNull();
  expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).has("Last-Event-ID")).toBe(false);
  await openSse("/x", "7", signal);
  expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get("Last-Event-ID")).toBe("7");
});

test("openSse throws the API's detail for an error status", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(JSON.stringify({ detail: "no turn" }), { status: 404 }))),
  );
  await expect(openSse("/x", null, new AbortController().signal)).rejects.toEqual(
    new ApiError(404, "no turn", { method: "GET", path: "/x" }),
  );
});

test("an event split across reads is parsed once complete", async () => {
  const events = await collect(
    streamOf('event: delta\nda', 'ta: {"text":"Hel', 'lo"}\n', '\nevent: done\ndata: {}\n\n'),
  );
  expect(events).toEqual([
    { event: "delta", data: { text: "Hello" } },
    { event: "done", data: {} },
  ]);
});

test("several events in one read, CRLF line ends, and a last event without a blank line", async () => {
  const events = await collect(
    streamOf('event: a\r\ndata: 1\r\n\r\nevent: b\ndata: 2\n\nevent: c\ndata: "x"'),
  );
  expect(events.map((e) => [e.event, e.data])).toEqual([
    ["a", 1],
    ["b", 2],
    ["c", "x"],
  ]);
});

test("a character split between two reads survives", async () => {
  const bytes = new TextEncoder().encode('event: delta\ndata: {"text":"żółw"}\n\n');
  // One byte into "ż", which is two bytes in UTF-8.
  const cut = new TextEncoder().encode('event: delta\ndata: {"text":"').length + 1;
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(bytes.slice(0, cut));
      controller.enqueue(bytes.slice(cut));
      controller.close();
    },
  });
  expect(await collect(body)).toEqual([{ event: "delta", data: { text: "żółw" } }]);
});

test("postSse throws the API's detail for an error status", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(new Response(JSON.stringify({ detail: "busy" }), { status: 409 })),
    ),
  );
  const run = async () => {
    for await (const _ of postSse("/x", {})) void _;
  };
  await expect(run()).rejects.toEqual(new ApiError(409, "busy", { method: "POST", path: "/x" }));
});
