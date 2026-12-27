import { apiErrorFrom } from "./client";

/**
 * One Server-Sent Event: its `event:` name, its parsed `data:` and, when the server numbers its
 * events, its `id:` (what a reader that lost the stream sends back to go on from there).
 */
export type SseEvent = { event: string; data: unknown; id?: string };

/**
 * One SSE block (the lines between two blank lines) as an event, or null for
 * a block without data (a comment or a `retry:` line).
 *
 * Several `data:` lines are one value joined with newlines (the SSE rule);
 * a value that is not JSON is passed on as text.
 */
export function parseBlock(block: string): SseEvent | null {
  let event = "message";
  let id: string | undefined;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
    else if (field === "id") id = value;
  }
  if (data.length === 0) return null;
  const text = data.join("\n");
  try {
    return { event, data: JSON.parse(text) as unknown, id };
  } catch {
    return { event, data: text, id };
  }
}

/**
 * The events of a streamed response body, as they arrive.
 *
 * The network cuts the stream wherever it likes: one read can end in the
 * middle of an event, or carry three. So bytes are decoded into a buffer and
 * only complete blocks (ending in a blank line) are parsed; the rest waits
 * for the next read.
 */
export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      // `stream: true` keeps a multi-byte character split across two reads.
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let end = buffer.indexOf("\n\n");
      while (end >= 0) {
        const parsed = parseBlock(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (parsed) yield parsed;
        end = buffer.indexOf("\n\n");
      }
    }
    const last = parseBlock((buffer + decoder.decode()).replace(/\r\n/g, "\n"));
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}

/**
 * POST JSON and read the answer as SSE. `EventSource` cannot send a POST
 * (or a body), so this is `fetch` plus `readSse`. An error status throws
 * `ApiError` before any event, like every other request.
 */
export async function* postSse(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): AsyncGenerator<SseEvent> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw await apiErrorFrom(response, "POST", path);
  if (!response.body) return;
  yield* readSse(response.body);
}

/**
 * GET a stream of numbered events, from the start or after `lastEventId`. `fetch` rather than
 * `EventSource`: it says why it failed, and it ends when the server ends it. Null: the server has
 * nothing after that event and never will (204).
 */
export async function openSse(
  path: string,
  lastEventId: string | null,
  signal: AbortSignal,
): Promise<AsyncGenerator<SseEvent> | null> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (lastEventId !== null) headers["Last-Event-ID"] = lastEventId;
  const response = await fetch(path, { headers, signal });
  if (!response.ok) throw await apiErrorFrom(response, "GET", path);
  if (response.status === 204 || !response.body) return null;
  return readSse(response.body);
}
