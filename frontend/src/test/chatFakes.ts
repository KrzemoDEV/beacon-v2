import type { AiStatus, Conversation, ConversationDetail, Proposal, Turn } from "../api/chat";
import { json, routeFetch } from "./fakes";

export const ON: AiStatus = {
  configured: true,
  reachable: true,
  detail: null,
  checked_at: null,
  default_model: "local-coder",
  fast_model: "local-fast",
  embed_model: null,
  models: ["local-coder", "big-model"],
  spec_models: ["local-coder", "big-model"],
  adr_models: ["local-coder", "big-model"],
  model_descriptions: { "local-coder": "The default", "big-model": "Strongest, slow" },
  model_endpoints: { "local-coder": "local", "big-model": "local" },
  endpoints: [],
};

export const minutesFromNow = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();

export function detail(overrides: Partial<ConversationDetail> = {}): ConversationDetail {
  return {
    conversation_id: "c1",
    title: "What is going on",
    model: null,
    created_at: minutesFromNow(-30),
    updated_at: minutesFromNow(-5),
    archived_at: null,
    messages: [],
    answering: false,
    turn: null,
    pending_proposals: 0,
    open_turn: null,
    proposals: [],
    ...overrides,
  };
}

export function summary(overrides: Partial<Conversation> = {}): Conversation {
  return {
    conversation_id: "c1",
    title: "What is going on",
    model: null,
    created_at: minutesFromNow(-30),
    updated_at: minutesFromNow(-5),
    archived_at: null,
    pending_proposals: 0,
    open_turn: null,
    ...overrides,
  };
}

export function message(
  seq: number,
  role: string,
  content: string,
  overrides: Partial<ConversationDetail["messages"][number]> = {},
): ConversationDetail["messages"][number] {
  return {
    message_id: `m${seq}`,
    seq,
    role,
    content,
    tool_calls: null,
    tool_call_id: null,
    tool_name: null,
    model: null,
    prompt_tokens: null,
    completion_tokens: null,
    untrusted: false,
    state: "complete",
    preview: null,
    tool_ok: null,
    notice: null,
    created_at: "2026-11-28T12:00:00Z",
    ...overrides,
  };
}

export function proposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    proposal_id: "p1",
    conversation_id: "c1",
    message_id: "m2",
    tool_call_id: "call_1",
    action: "stop_session",
    payload: { session_id: "s1" },
    policy: "confirm",
    status: "pending",
    read_untrusted: true,
    decided_by_kind: null,
    decided_at: null,
    executed_at: null,
    expires_at: minutesFromNow(50),
    result: null,
    error: null,
    created_at: minutesFromNow(-10),
    asks_for: null,
    ...overrides,
  };
}

/** One SSE block, numbered as the server numbers a turn's events. */
export function sseBlock(id: number, event: string, data: unknown): string {
  return `id: ${id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

/** An SSE body the test feeds event by event, numbered from 1 (or from `first`). */
export function controlledStream(first = 1) {
  const encoder = new TextEncoder();
  let next = first;
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  return {
    body,
    send(event: string, data: unknown) {
      controller.enqueue(encoder.encode(sseBlock(next++, event, data)));
    },
    close: () => controller.close(),
  };
}

export const C1 = "/api/chat/conversations/c1";

/** Turn t1 of conversation c1, running since a moment ago. */
export function turn(overrides: Partial<Turn> = {}): Turn {
  return {
    turn_id: "t1",
    status: "running",
    model: "local-coder",
    queue_position: null,
    start_seq: 1,
    error: null,
    error_kind: null,
    created_at: minutesFromNow(0),
    started_at: minutesFromNow(0),
    finished_at: null,
    stopping: false,
    ...overrides,
  };
}

/**
 * The server's side of turn t1 in c1. `stored` is what GET answers now. A posted message is stored
 * and starts the turn; its events are what the test sends on `stream`; `finish` stores the end and
 * sends the last event.
 */
export function turnServer(before: ConversationDetail = detail()) {
  const stream = controlledStream();
  const server = {
    stored: before,
    stream,
    finish(
      after: Partial<ConversationDetail> = {},
      [event, data]: [string, unknown] = ["done", { message_id: "m2", model: "local-coder", usage: {} }],
    ) {
      server.stored = {
        ...server.stored,
        answering: false,
        turn: turn({ status: "done", finished_at: minutesFromNow(0) }),
        ...after,
      };
      stream.send(event, data);
      stream.close();
    },
    routes: {
      [`GET ${C1}`]: () => json(200, server.stored),
      [`POST ${C1}/messages`]: (init?: RequestInit) => {
        const { content } = JSON.parse(String(init?.body)) as { content: string };
        const seq = server.stored.messages.length + 1;
        server.stored = {
          ...server.stored,
          answering: true,
          messages: [...server.stored.messages, message(seq, "user", content)],
          turn: turn({ start_seq: seq }),
        };
        return new Response(sseBlock(1, "status", { state: "queued", detail: null }), { status: 200 });
      },
      [`GET ${C1}/turns/t1/stream`]: () => new Response(stream.body, { status: 200 }),
    },
  };
  return server;
}

/** An open conversation c1 whose stored copy is `stored`, plus extra routes. */
export function openConversation(
  stored: ConversationDetail,
  routes: Record<string, (init?: RequestInit) => Response | Promise<Response>> = {},
) {
  return routeFetch({
    "GET /api/ai/status": () => json(200, ON),
    "GET /api/chat/conversations": () => json(200, [summary()]),
    "GET /api/chat/conversations/c1": () => json(200, stored),
    ...routes,
  });
}
