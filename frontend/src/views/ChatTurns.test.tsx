import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import {
  C1,
  controlledStream,
  detail,
  message,
  minutesFromNow,
  ON,
  openConversation,
  sseBlock,
  summary,
  turn,
  turnServer,
} from "../test/chatFakes";
import { FakeEventSource, health, json, renderWithProviders, routeFetch } from "../test/fakes";
import { stubViewport } from "../test/viewport";

// Turns run on the server; the panel only watches them. These tests are about watching: attaching,
// Stop, the queue, how a turn ended, and the notice of an answer that finished elsewhere.

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const STREAM = `${C1}/turns/t1/stream`;
const STOP = `POST ${C1}/turns/t1/stop`;

/** c1 as a reload finds it in the middle of turn t1: the server has saved part of the answer. */
const midTurn = () =>
  detail({
    answering: true,
    turn: turn({ start_seq: 1, started_at: minutesFromNow(-6.5) }),
    messages: [
      message(1, "user", "why does it stall?"),
      message(2, "assistant", ""),
      message(3, "tool", "[]", { tool_name: "list_sessions", preview: "3 sessions", tool_ok: true }),
      message(4, "assistant", "All three stop", { state: "interrupted" }),
    ],
  });

function requests(fetchMock: { mock: { calls: [string, RequestInit?][] } }, url: string) {
  return fetchMock.mock.calls.filter(([called]) => called === url);
}

// --- Attaching ----------------------------------------------------------------------------

test("a reload during a turn attaches to it and shows each word and tool call once", async () => {
  const server = turnServer(midTurn());
  const fetchMock = openConversation(server.stored, server.routes);
  renderWithProviders("/chat/c1");
  const log = await screen.findByRole("log", { name: "Messages" });
  server.stream.send("status", { state: "queued", detail: null });
  server.stream.send("status", { state: "thinking", detail: null });
  server.stream.send("tool_call", { id: "k1", name: "list_sessions", args_preview: "{}" });
  server.stream.send("tool_result", { id: "k1", name: "list_sessions", ok: true, preview: "3 sessions" });
  server.stream.send("delta", { text: "All three stop" });
  server.stream.send("delta", { text: " at one query." });

  expect(await within(log).findByText("All three stop at one query.")).toBeInTheDocument();
  expect(within(log).getAllByText(/All three stop/)).toHaveLength(1);
  expect(within(log).getAllByText("list_sessions")).toHaveLength(1);
  expect(within(log).getByText("why does it stall?")).toBeInTheDocument();
  expect(within(log).getByText("answering · 6 min")).toBeInTheDocument();
  expect(screen.getByText("Runs on the server: you can close this tab")).toBeInTheDocument();
  expect(requests(fetchMock, STREAM)).toHaveLength(1);

  // The stored copy replaces the replay, once.
  server.finish({
    messages: [
      ...midTurn().messages.slice(0, 3),
      message(4, "assistant", "All three stop at one query.", { model: "local-coder" }),
    ],
  });
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
  expect(within(log).getAllByText("All three stop at one query.")).toHaveLength(1);
  expect(within(log).getAllByText("list_sessions")).toHaveLength(1);
  expect(within(log).queryByText(/answering/)).not.toBeInTheDocument();
});

test("a stream cut in the middle of an event goes on after the last whole one", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const rest = controlledStream(3);
  const answers = [
    // Cut inside event 3.
    () =>
      new Response(
        sseBlock(1, "status", { state: "thinking", detail: null }) +
          sseBlock(2, "delta", { text: "one " }) +
          'id: 3\nevent: delta\ndata: {"te',
      ),
    () => new Response(rest.body),
  ];
  const fetchMock = openConversation(
    detail({ answering: true, turn: turn(), messages: [message(1, "user", "count")] }),
    { [`GET ${STREAM}`]: () => answers.shift()!() },
  );
  renderWithProviders("/chat/c1");
  expect(await screen.findByText("one")).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(2_000));
  rest.send("delta", { text: "two" });
  expect(await screen.findByText("one two")).toBeInTheDocument();
  const resumed = requests(fetchMock, STREAM)[1]?.[1];
  expect(new Headers(resumed?.headers).get("Last-Event-ID")).toBe("2");
});

test("a turn that ended while the page loaded shows its stored answer (204)", async () => {
  const stored = midTurn();
  let answer = stored;
  openConversation(stored, {
    [`GET ${C1}`]: () => json(200, answer),
    [`GET ${STREAM}`]: () => {
      answer = detail({
        turn: turn({ status: "done" }),
        messages: [message(1, "user", "why?"), message(2, "assistant", "The lock.")],
      });
      return json(204, null);
    },
  });
  renderWithProviders("/chat/c1");
  expect(await screen.findByText("The lock.")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("the reaction queued behind a turn is watched once that turn has ended", async () => {
  const server = turnServer(midTurn());
  const next = controlledStream();
  openConversation(server.stored, {
    ...server.routes,
    [`GET ${C1}/turns/t2/stream`]: () => new Response(next.body),
  });
  renderWithProviders("/chat/c1");
  server.stream.send("delta", { text: "First answer." });
  expect(await screen.findByText("First answer.")).toBeInTheDocument();
  server.finish({
    answering: true,
    turn: turn({ turn_id: "t2", start_seq: 2 }),
    messages: [message(1, "user", "go"), message(2, "assistant", "First answer.")],
  });
  next.send("delta", { text: "It ran." });
  expect(await screen.findByText("It ran.")).toBeInTheDocument();
  expect(screen.getAllByText("First answer.")).toHaveLength(1);
});

// --- Stop -----------------------------------------------------------------------------------

test("Stop calls the stop route, says so, and the composer comes back with the focus", async () => {
  const server = turnServer(midTurn());
  const fetchMock = openConversation(server.stored, {
    ...server.routes,
    [STOP]: () => {
      server.stored = { ...server.stored, turn: turn({ stopping: true }) };
      return json(200, server.stored.turn);
    },
  });
  renderWithProviders("/chat/c1");
  const stop = await screen.findByRole("button", { name: "Stop" });
  expect(screen.getByText("The answer keeps running if you leave")).toBeInTheDocument();
  await userEvent.click(stop);
  expect(await screen.findByText("stopping")).toBeInTheDocument();
  expect(screen.getByText("Closing the request to the model")).toBeInTheDocument();
  expect(requests(fetchMock, `${C1}/turns/t1/stop`)).toHaveLength(1);
  // A second press while it stops asks nothing more.
  await userEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(requests(fetchMock, `${C1}/turns/t1/stop`)).toHaveLength(1);

  server.finish({ turn: turn({ status: "cancelled", finished_at: minutesFromNow(0) }) }, [
    "error",
    { kind: "cancelled", detail: "stopped by the operator" },
  ]);
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveFocus();
  // The text so far stays, and the ending is a quiet line, not a failure.
  expect(screen.getByText("All three stop")).toBeInTheDocument();
  expect(screen.getByText("You stopped this answer.")).toBeInTheDocument();
  expect(screen.queryByText("The orchestrator could not answer")).not.toBeInTheDocument();
});

test("a Stop that failed says so and can be pressed again", async () => {
  const server = turnServer(midTurn());
  openConversation(server.stored, {
    ...server.routes,
    [STOP]: () => json(500, { detail: "database is down" }),
  });
  renderWithProviders("/chat/c1");
  await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
  expect(await screen.findByText("The answer was not stopped")).toBeInTheDocument();
  expect(screen.getByText("database is down")).toBeInTheDocument();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Stop" })).not.toHaveAttribute("aria-busy"),
  );
});

test("a double click on Send does not stop the answer it starts", async () => {
  const server = turnServer();
  const fetchMock = openConversation(detail(), server.routes);
  renderWithProviders("/chat/c1");
  await userEvent.type(await screen.findByRole("textbox", { name: "Message" }), "hi");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  // The second of two quick clicks.
  await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
  expect(requests(fetchMock, `${C1}/turns/t1/stop`)).toHaveLength(0);
});

test("on a phone Stop is an icon with a name, in the place of Send", async () => {
  stubViewport(true);
  const server = turnServer(midTurn());
  openConversation(server.stored, server.routes);
  renderWithProviders("/chat/c1");
  expect(await screen.findByRole("button", { name: "Stop" })).toHaveTextContent("");
  expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
  expect(screen.getByText("Runs on the server: you can close this page")).toBeInTheDocument();
});

// --- The queue --------------------------------------------------------------------------------

const queued = (position: number) =>
  detail({
    answering: true,
    turn: turn({ status: "queued", queue_position: position, start_seq: null, started_at: null }),
    messages: [message(1, "user", "plan it")],
  });

test("a queued turn shows its place in line, then answers", async () => {
  const server = turnServer(queued(2));
  openConversation(server.stored, server.routes);
  renderWithProviders("/chat/c1");
  server.stream.send("status", { state: "queued", detail: "waiting for a free slot" });
  expect(await screen.findByText("Waiting for a free slot. 2nd in line.")).toBeInTheDocument();
  expect(screen.getByText("queued")).toBeInTheDocument();
  expect(screen.queryByText("thinking…")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  expect(screen.getByText("Starts by itself, also without this tab")).toBeInTheDocument();

  // The turn ahead ended: the live stream says a conversation changed.
  server.stored = queued(1);
  act(() => FakeEventSource.latest().emit("chat", { type: "chat", conversation_id: "c9" }));
  expect(await screen.findByText("Waiting for a free slot. 1st in line.")).toBeInTheDocument();

  server.stream.send("status", { state: "thinking", detail: null });
  expect(await screen.findByText("thinking…")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
});

test("Cancel ends a queued turn", async () => {
  const server = turnServer(queued(1));
  openConversation(server.stored, {
    ...server.routes,
    [STOP]: () => {
      const cancelled = turn({ status: "cancelled", started_at: null, finished_at: minutesFromNow(0) });
      server.finish({ turn: cancelled }, ["error", { kind: "cancelled", detail: "stopped by the operator" }]);
      return json(200, cancelled);
    },
  });
  renderWithProviders("/chat/c1");
  await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
  expect(screen.getByText("You stopped this answer.")).toBeInTheDocument();
});

test("a queued turn says when the worker that would start it is gone", async () => {
  const server = turnServer(queued(1));
  openConversation(server.stored, {
    ...server.routes,
    "GET /api/health": () => json(200, health({ worker_seen_at: minutesFromNow(-12) })),
  });
  renderWithProviders("/chat/c1");
  expect(await screen.findByText("The worker was last seen 12 min ago")).toBeInTheDocument();
  expect(screen.getByText("Answers start once it is back.")).toBeInTheDocument();
});

// --- How a turn ended ---------------------------------------------------------------------------

test.each([
  ["cancelled", turn({ status: "cancelled" }), "You stopped this answer."],
  [
    "interrupted",
    turn({ status: "interrupted", error: "the worker stopped" }),
    "The worker restarted before the answer was finished. Nothing was repeated; ask again to continue.",
  ],
  [
    "never started",
    turn({ status: "interrupted", started_at: null, error: "AI was switched off before the turn started" }),
    "AI was switched off before the turn started.",
  ],
  [
    "out of time",
    turn({
      status: "error",
      error_kind: "turn_timeout",
      started_at: "2026-12-01T10:00:00Z",
      finished_at: "2026-12-01T10:30:01Z",
    }),
    "Stopped after 30 min, the longest a turn may run.",
  ],
])("a turn that was %s says so when the conversation is opened later", async (_name, ended, text) => {
  openConversation(detail({ turn: ended, messages: [message(1, "user", "plan it")] }));
  renderWithProviders("/chat/c1");
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(screen.queryByText("The orchestrator could not answer")).not.toBeInTheDocument();
});

test("a turn the model failed still shows the red callout", async () => {
  const server = turnServer(midTurn());
  openConversation(server.stored, server.routes);
  renderWithProviders("/chat/c1");
  await screen.findByRole("button", { name: "Stop" });
  server.finish({ turn: turn({ status: "error", error_kind: "budget", error: "too many rounds" }) }, [
    "error",
    { kind: "budget", detail: "too many rounds" },
  ]);
  expect(await screen.findByText("The orchestrator could not answer")).toBeInTheDocument();
  expect(screen.getByText("budget: too many rounds")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("a turn that failed before it was watched still says why", async () => {
  const server = turnServer();
  const post = server.routes[`POST ${C1}/messages`]!;
  openConversation(detail(), {
    ...server.routes,
    [`POST ${C1}/messages`]: (init?: RequestInit) => {
      const accepted = post(init);
      server.finish({ turn: turn({ status: "error", error_kind: "ai_failed", error: "connection refused" }) }, [
        "error",
        { kind: "ai_failed", detail: "connection refused" },
      ]);
      return accepted;
    },
  });
  renderWithProviders("/chat/c1");
  await userEvent.type(await screen.findByRole("textbox", { name: "Message" }), "hi");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("ai_failed: connection refused")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("a send that ends does not drop the message on its way in another conversation", async () => {
  const held: ((response: Response) => void)[] = [];
  const hold = () => new Promise<Response>((resolve) => held.push(resolve));
  const second = detail({ conversation_id: "c2", title: "Plan the migration" });
  openConversation(detail(), {
    "GET /api/chat/conversations": () =>
      json(200, [summary(), summary({ conversation_id: "c2", title: "Plan the migration" })]),
    "GET /api/chat/conversations/c2": () => json(200, second),
    [`POST ${C1}/messages`]: hold,
    "POST /api/chat/conversations/c2/messages": hold,
  });
  renderWithProviders("/chat/c1");
  await userEvent.type(await screen.findByRole("textbox", { name: "Message" }), "first");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await userEvent.click(screen.getByRole("link", { name: /Plan the migration/ }));
  await userEvent.type(await screen.findByRole("textbox", { name: "Message" }), "second");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await act(async () => {
    held[0]!(new Response(sseBlock(1, "status", { state: "queued", detail: null }), { status: 200 }));
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
  expect(screen.getByText("second")).toBeInTheDocument();
});

// --- The list and the notice ------------------------------------------------------------------------

test("the list says which conversations are answering and which wait", async () => {
  openConversation(detail(), {
    "GET /api/chat/conversations": () =>
      json(200, [
        summary({
          title: "Export stalls",
          pending_proposals: 1,
          open_turn: { status: "running", queue_position: null, started_at: minutesFromNow(-6.5) },
        }),
        summary({
          conversation_id: "c2",
          title: "Plan the migration",
          open_turn: { status: "queued", queue_position: 3, started_at: null },
        }),
        summary({ conversation_id: "c3", title: "Idle one" }),
      ]),
  });
  renderWithProviders("/chat");
  const running = await screen.findByRole("link", { name: /Export stalls/ });
  expect(running).toHaveTextContent("running · 6 min");
  expect(within(running).getByText("answering")).toBeInTheDocument();
  expect(within(running).getByText("1 waiting")).toBeInTheDocument();
  const waiting = screen.getByRole("link", { name: /Plan the migration/ });
  expect(waiting).toHaveTextContent("queued · 3rd in line");
  expect(screen.getByRole("link", { name: /Idle one/ })).not.toHaveTextContent(/answering|queued|ready/);
});

const finished = (conversation_id: string, status = "done") =>
  act(() => FakeEventSource.latest().emit("chat_turn", { type: "chat_turn", conversation_id, turn_id: "t1", status }));

test("an answer that finished elsewhere shows a notice on any page until it is opened", async () => {
  routeFetch({
    "GET /api/ai/status": () => json(200, ON),
    "GET /api/machines": () => json(200, []),
    "GET /api/chat/conversations": () =>
      json(200, [summary({ title: "Proration" }), summary({ conversation_id: "c2", title: "Ledger" })]),
    [`GET ${C1}`]: () => json(200, detail({ title: "Proration" })),
  });
  const { router } = renderWithProviders("/machines");
  await screen.findByRole("button", { name: "Add machine" });
  finished("c1", "running");
  finished("c1", "cancelled");
  expect(screen.queryByText("Answer ready")).not.toBeInTheDocument();

  finished("c1");
  finished("c1");
  expect(await screen.findByText("Proration")).toBeInTheDocument();
  expect(screen.getAllByText("Answer ready")).toHaveLength(1);
  expect(screen.getByText("Proration").closest('[role="status"]')).not.toBeNull();

  // The list flags it too, and opening it clears both.
  await act(() => router.navigate("/chat"));
  const item = await screen.findByRole("link", { name: /Proration/ });
  expect(item).toHaveTextContent("answer ready");
  expect(item).toHaveTextContent("finished while you were away");
  await userEvent.click(screen.getByRole("link", { name: "Open" }));
  expect(router.state.location.pathname).toBe("/chat/c1");
  await waitFor(() => expect(screen.queryByText("Answer ready")).not.toBeInTheDocument());
  expect(screen.queryByText("answer ready")).not.toBeInTheDocument();
});

test("the open conversation gets no notice when its answer is done", async () => {
  openConversation(detail());
  renderWithProviders("/chat/c1");
  await screen.findByRole("heading", { name: "What is going on" });
  finished("c1");
  expect(screen.queryByText("Answer ready")).not.toBeInTheDocument();
  finished("c2");
  expect(await screen.findByText("Answer ready")).toBeInTheDocument();
});
