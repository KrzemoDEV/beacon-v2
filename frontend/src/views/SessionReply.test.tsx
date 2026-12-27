import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { SessionDetail, SessionMessage } from "../api/client";
import { stubViewport } from "../test/viewport";
import {
  FakeEventSource,
  health,
  json,
  lease,
  renderWithProviders,
  routeFetch,
  session,
  sessionMessage,
  task,
} from "../test/fakes";
import { eventPage, sessionDetail, sessionStats, taskCounts } from "../test/sessionFakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  // The clock only, so "10 min ago" is stable; timeouts stay real for findBy.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-11-21T12:10:00Z"));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/**
 * The server's list of replies as a variable the test can change, and the
 * routes the page needs. `send` answers the POST the way the server does:
 * it stores the reply and returns it.
 */
function serve({
  messages = [],
  state = { messages },
  status = "working",
  send = (text: string) => json(201, sessionMessage({ message_id: "new", text })),
  detail: overrides = {},
  routes: extra = {},
}: {
  messages?: SessionMessage[];
  /** The server's list, when the test's own routes must change it. */
  state?: { messages: SessionMessage[] };
  status?: SessionDetail["status"];
  send?: (text: string) => Response;
  /** Fields of the session's own page that differ from the default (`can_reply`, `reply_blocked`, `tool`). */
  detail?: Partial<SessionDetail>;
  routes?: Parameters<typeof routeFetch>[0];
} = {}) {
  const fetchMock = routeFetch({
    "GET /api/sessions": () => json(200, [session({ status })]),
    "GET /api/sessions/s1": () => json(200, sessionDetail({ status, ...overrides })),
    "GET /api/sessions/s1/events?turns=3": () => json(200, eventPage([])),
    "GET /api/sessions/s1/messages": () => json(200, state.messages),
    "POST /api/sessions/s1/messages": (init) => {
      const { text } = JSON.parse(String(init?.body)) as { text: string };
      const response = send(text);
      if (response.status === 201) {
        state.messages = [sessionMessage({ message_id: "new", text }), ...state.messages];
      }
      return response;
    },
    "GET /api/tasks": () => json(200, []),
    "GET /api/projects": () => json(200, []),
    "GET /api/machines": () => json(200, []),
    "GET /api/health": () => json(200, health()),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 0, default_partition_rows: 0 }),
    "GET /api/ledger/quarantine": () => json(200, []),
    "GET /api/tasks/counts": () => json(200, taskCounts()),
    "GET /api/sessions/stats": () => json(200, sessionStats()),
    ...extra,
  });
  return { state, fetchMock };
}

/** The calls a fetch stub recorded: `[url, init]`. */
type FetchStub = { mock: { calls: [string, RequestInit?][] } };

function posts(fetchMock: FetchStub, path: string) {
  return fetchMock.mock.calls.filter(([url, init]) => url === path && init?.method === "POST");
}

const box = () => screen.findByRole("textbox", { name: "Your reply" });
const sendButton = () => screen.getByRole("button", { name: "Send reply" });

const option = (value: string, label: string, selected = false) => ({ value, label, selected });
const question: SessionDetail["question"] = {
  event_id: "e-ask",
  blocks: [
    { kind: "text", text: "Two things before the ADR.", pre: false },
    { kind: "choice", name: "openapi", label: "Keep the command?", answer: "one", other: true, options: [option("keep", "Keep it", true), option("drop", "Drop it")] },
    { kind: "choice", name: "parts", label: "Parts", answer: "many", other: false, options: [option("ci", "CI"), option("tf", "Terraform")] },
    { kind: "choice", name: "urgent", label: "urgent", answer: "flag", other: false, options: [option("on", "Urgent")] },
    { kind: "choice", name: "fix", label: "Fix the badge?", answer: "yesno", other: false, options: [option("true", "Fix"), option("false", "Ignore")] },
    { kind: "input", name: "days", label: "Days", input: "number", value: "30" },
    { kind: "input", name: "why", label: "Why?", input: "textarea", value: "" },
  ],
};
const asking = { tool: "omp", waiting_for: "input", question } as const;

const sentAnswers = (fetchMock: FetchStub) =>
  posts(fetchMock, "/api/sessions/s1/messages").map(([, init]) => {
    const { text } = JSON.parse(String(init?.body)) as { text: string };
    return JSON.parse(text.replace(/^User answers:\n/, "")) as unknown;
  });

test("a question is shown as its controls, preselected as omp had them, and the choices go as the reply", async () => {
  const { fetchMock } = serve({ status: "waiting", detail: asking });
  const user = userEvent.setup();
  renderWithProviders("/sessions/s1");

  const store = await screen.findByRole("group", { name: "Keep the command?" });
  // The question is in the wide column, above the turns.
  const turns = screen.getByRole("region", { name: "Activity" });
  expect(store.compareDocumentPosition(turns) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(store.closest("section")?.parentElement).toBe(turns.parentElement);
  expect(screen.getByText("Two things before the ADR.")).toBeInTheDocument();
  expect(within(store).getByRole("radio", { name: "Keep it" })).toBeChecked();

  await user.click(within(store).getByRole("radio", { name: "Drop it" }));
  await user.click(screen.getByRole("checkbox", { name: "Terraform" }));
  await user.click(screen.getByRole("checkbox", { name: "CI" }));
  await user.click(screen.getByRole("radio", { name: "Ignore" }));
  await user.type(screen.getByRole("textbox", { name: "Why?" }), "simpler");
  await user.click(screen.getByRole("button", { name: "Send answer" }));

  expect(await screen.findByText("Answer queued. The session gets it within seconds.")).toBeInTheDocument();
  expect(sentAnswers(fetchMock)).toEqual([{ openapi: "drop", parts: ["ci", "tf"], fix: false, days: 30, why: "simpler" }]);
  expect(screen.getByRole("button", { name: "Send answer" })).toBeDisabled();
});

test("typing an Other answer takes the place of the chosen option, and picking one drops the text", async () => {
  const { fetchMock } = serve({ status: "waiting", detail: asking });
  const user = userEvent.setup();
  renderWithProviders("/sessions/s1");

  const other = await screen.findByRole("textbox", { name: "Other: Keep the command?" });
  await user.type(other, "move it to CI");
  expect(screen.getByRole("radio", { name: "Keep it" })).not.toBeChecked();
  await user.click(screen.getByRole("radio", { name: "Keep it" }));
  expect(other).toHaveValue("");

  await user.type(other, "move it to CI");
  await user.click(screen.getByRole("button", { name: "Send answer" }));
  expect(sentAnswers(fetchMock)).toEqual([{ openapi: "move it to CI", parts: [], days: 30 }]);
});

test("nothing chosen cannot be sent, and a session that takes no reply has its question switched off", async () => {
  const blank: SessionDetail["question"] = { event_id: "e", blocks: [question!.blocks[2]] };
  serve({ status: "waiting", detail: { ...asking, question: blank } });
  const view = renderWithProviders("/sessions/s1");
  expect(await screen.findByRole("button", { name: "Send answer" })).toBeDisabled();
  view.unmount();

  serve({ status: "waiting", detail: { ...asking, can_reply: false, reply_blocked: "directives_off" } });
  renderWithProviders("/sessions/s1");
  const radio = await screen.findByRole("radio", { name: "Keep it" });
  expect(radio).toBeDisabled();
  expect(screen.getByRole("button", { name: "Send answer" })).toBeDisabled();
  // The reason is where the answer would be given, not only by the reply field.
  const card = radio.closest("section")!;
  expect(card).toHaveTextContent("Replies to sessions are switched off in this Beacon.");
  expect(card).toHaveTextContent("Answer in the terminal on");
  expect(card).not.toHaveTextContent("Your answer closes the question");
});

test("a question stays answerable when the session has gone quiet on its form", async () => {
  serve({ status: "waiting", detail: { ...asking, stale: true } });
  renderWithProviders("/sessions/s1");

  expect(await screen.findByRole("button", { name: "Send answer" })).toBeEnabled();
});

test("the card has a labelled box, a disabled Send while empty and says nothing was sent yet", async () => {
  serve();
  renderWithProviders("/sessions/s1");

  expect(await box()).toHaveValue("");
  expect(sendButton()).toBeDisabled();
  expect(await screen.findByText("No replies yet")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Reply" })).toBeInTheDocument();
});

test("sending clears the box, keeps focus in it and lists the reply as pending", async () => {
  const { fetchMock } = serve();
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.type(await box(), "Use the staging database.");
  await user.click(sendButton());

  const list = await screen.findByRole("list", { name: /^Replies sent/ });
  expect(within(list).getByText("Use the staging database.")).toBeInTheDocument();
  expect(within(list).getByText("pending")).toBeInTheDocument();
  expect(JSON.parse(String(posts(fetchMock, "/api/sessions/s1/messages")[0]?.[1]?.body))).toEqual({
    text: "Use the staging database.",
  });
  expect(screen.getByRole("textbox", { name: "Your reply" })).toHaveValue("");
  expect(screen.getByRole("textbox", { name: "Your reply" })).toHaveFocus();
  const card = screen.getByRole("region", { name: "Reply" });
  expect(within(card).getByRole("status")).toHaveTextContent("Reply queued");
});

test.each([
  [409, "directives_off", /switched off/],
  [422, "secret_detected", /looks like it contains a secret/],
  [409, "too_many_pending", /Too many replies/],
])("a %i (%s) is explained in words, not in the server's, and the text stays", async (status, code, words) => {
  serve({ send: () => json(status, { detail: "BEACON_DIRECTIVES_ENABLED / rule 'aws-access-key'", code }) });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.type(await box(), "my reply");
  await user.click(sendButton());

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(words);
  expect(alert).not.toHaveTextContent("BEACON_");
  expect(screen.getByRole("textbox", { name: "Your reply" })).toHaveValue("my reply");
  expect(sendButton()).toBeEnabled();
  expect(screen.queryByText("my reply", { selector: "li *" })).not.toBeInTheDocument();
});

test("a refusal with no code shows the server's message", async () => {
  serve({ send: () => json(500, { detail: "database is down" }) });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.type(await box(), "my reply");
  await user.click(sendButton());

  expect(await screen.findByRole("alert")).toHaveTextContent("database is down");
});

test("editing the text after a refusal clears the refusal", async () => {
  serve({ send: () => json(409, { detail: "directives are off", code: "directives_off" }) });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.type(await box(), "a");
  await user.click(sendButton());
  await screen.findByRole("alert");
  await user.type(screen.getByRole("textbox", { name: "Your reply" }), "b");

  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("the limit: a counter close to it, Send disabled beyond it", async () => {
  serve();
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();
  const field = await box();

  await user.click(field);
  await user.paste("a".repeat(3500));
  expect(screen.queryByText(/characters? left/)).not.toBeInTheDocument();

  await user.paste("a".repeat(500));
  expect(screen.getByText("0 characters left")).toBeInTheDocument();
  expect(sendButton()).toBeEnabled();

  await user.paste("a");
  expect(screen.getByText("1 character over the 4000 limit")).toBeInTheDocument();
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(sendButton()).toBeDisabled();
});

test("Ctrl+Enter and Cmd+Enter send, a plain Enter is a new line", async () => {
  const { fetchMock } = serve();
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();
  const field = await box();

  await user.type(field, "first{Enter}second");
  expect(field).toHaveValue("first\nsecond");
  expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(0);

  await user.keyboard("{Control>}{Enter}{/Control}");
  await waitFor(() => expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(1));
  await waitFor(() => expect(field).toHaveValue(""));

  await user.type(field, "again");
  await user.keyboard("{Meta>}{Enter}{/Meta}");
  await waitFor(() => expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(2));
});

test("a reply of only blanks cannot be sent", async () => {
  serve();
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.type(await box(), "   ");
  expect(sendButton()).toBeDisabled();
});

test("each status is a word; only a pending reply can be cancelled", async () => {
  serve({
    messages: [
      sessionMessage({ message_id: "m4", text: "fourth", status: "cancelled" }),
      sessionMessage({ message_id: "m3", text: "third", status: "expired" }),
      sessionMessage({
        message_id: "m2",
        text: "second",
        status: "delivered",
        delivered_at: "2026-11-21T12:05:00Z",
      }),
      sessionMessage({ message_id: "m1", text: "first", status: "pending" }),
    ],
  });
  renderWithProviders("/sessions/s1");

  const items = within(await screen.findByRole("list", { name: /^Replies sent/ })).getAllByRole(
    "listitem",
  );
  expect(items).toHaveLength(4);
  expect(within(items[0]!).getByText("cancelled")).toBeInTheDocument();
  expect(within(items[1]!).getByText("expired")).toBeInTheDocument();
  expect(within(items[2]!).getByText("delivered")).toBeInTheDocument();
  expect(within(items[2]!).getByText("5 min ago", { selector: "time" })).toBeInTheDocument();
  expect(within(items[3]!).getByText("pending")).toBeInTheDocument();
  for (const item of items.slice(0, 3)) {
    expect(within(item).queryByRole("button", { name: /Cancel/ })).not.toBeInTheDocument();
  }
  expect(
    within(items[3]!).getByRole("button", { name: "Cancel reply: first" }),
  ).toBeInTheDocument();
});

test("cancelling a pending reply marks it cancelled and puts focus on its row", async () => {
  const pending = sessionMessage({ text: "Use the staging database." });
  const state = { messages: [pending] };
  const { fetchMock } = serve({
    state,
    routes: {
      "POST /api/sessions/s1/messages/m1/cancel": () => {
        state.messages = [{ ...pending, status: "cancelled" }];
        return json(200, state.messages[0]);
      },
    },
  });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.click(
    await screen.findByRole("button", { name: "Cancel reply: Use the staging database." }),
  );

  const item = within(await screen.findByRole("list", { name: /^Replies sent/ })).getByRole(
    "listitem",
  );
  await waitFor(() => expect(within(item).getByText("cancelled")).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: /Cancel reply/ })).not.toBeInTheDocument();
  expect(item).toHaveFocus();
  expect(posts(fetchMock, "/api/sessions/s1/messages/m1/cancel")).toHaveLength(1);
});

test("a cancel that fails shows why and the button can be used again", async () => {
  serve({
    messages: [sessionMessage()],
    routes: {
      "POST /api/sessions/s1/messages/m1/cancel": () => json(500, { detail: "database is down" }),
    },
  });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.click(await screen.findByRole("button", { name: /Cancel reply/ }));

  expect(await screen.findByRole("alert")).toHaveTextContent("database is down");
  expect(screen.getByRole("button", { name: /Cancel reply/ })).toBeEnabled();
});

test("cancelling a reply that was delivered meanwhile shows it as delivered", async () => {
  const pending = sessionMessage();
  const state = { messages: [pending] };
  serve({
    state,
    routes: {
      "POST /api/sessions/s1/messages/m1/cancel": () => {
        state.messages = [{ ...pending, status: "delivered", delivered_at: "2026-11-21T12:09:00Z" }];
        return json(409, { detail: "The reply was already delivered." });
      },
    },
  });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  await user.click(await screen.findByRole("button", { name: /Cancel reply/ }));

  expect(await screen.findByText("delivered")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Cancel reply/ })).not.toBeInTheDocument();
});

test("a session_message frame re-reads the list", async () => {
  const { state } = serve();
  renderWithProviders("/sessions/s1");
  await screen.findByText("No replies yet");

  state.messages = [sessionMessage({ text: "sent from another tab" })];
  act(() => FakeEventSource.latest().emit("session_message", { session_id: "s1", message_id: "m1" }));

  expect(await screen.findByText("sent from another tab")).toBeInTheDocument();
});

describe("while a reply is pending", () => {
  // These tests drive the interval with fake timers; the other tests keep them real.
  beforeEach(() => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-11-21T12:10:00Z"));
  });

  test("the list is re-read every 15 seconds, as a fallback for a missed frame", async () => {
    const { state, fetchMock } = serve({ messages: [sessionMessage()] });
    renderWithProviders("/sessions/s1");
    await screen.findByText("pending");
    const reads = () =>
      fetchMock.mock.calls.filter(([url]) => url === "/api/sessions/s1/messages").length;
    const before = reads();

    state.messages = [
      sessionMessage({ status: "delivered", delivered_at: "2026-11-21T12:10:05Z" }),
    ];
    await act(() => vi.advanceTimersByTimeAsync(15_000));

    expect(await screen.findByText("delivered")).toBeInTheDocument();
    expect(reads()).toBeGreaterThan(before);
  });

  test("nothing polls once no reply is pending", async () => {
    const { fetchMock } = serve({ messages: [sessionMessage({ status: "expired" })] });
    renderWithProviders("/sessions/s1");
    await screen.findByText("expired");
    const reads = () =>
      fetchMock.mock.calls.filter(([url]) => url === "/api/sessions/s1/messages").length;
    const before = reads();

    await act(() => vi.advanceTimersByTimeAsync(60_000));

    expect(reads()).toBe(before);
  });
});

test.each([
  ["working", "claude-code", /end of the current turn or with the next prompt/],
  ["idle", "claude-code", /not working now.*next prompt/],
  ["waiting", "claude-code", /waits for an answer in its terminal.*next turn/],
  ["waiting", "omp", /asking a question, your reply answers it.*permission prompt is answered in its terminal/],
] as const)("the hint for a %s %s session says when the reply arrives", async (status, tool, words) => {
  serve({ status, detail: { tool } });
  renderWithProviders("/sessions/s1");

  const field = await box();
  const description = field
    .getAttribute("aria-describedby")!
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
  expect(description).toMatch(words);
  expect(description).toMatch(/an hour/);
  // Never blocks sending.
  await userEvent.type(field, "hello");
  expect(sendButton()).toBeEnabled();
});

test("when the server says replies are off, the box is disabled and the reason is next to it", async () => {
  serve({ detail: { can_reply: false, reply_blocked: "tool_unsupported", tool: "codex" } });
  renderWithProviders("/sessions/s1");

  const field = await box();
  expect(field).toBeDisabled();
  expect(sendButton()).toBeDisabled();
  const reason = "Beacon cannot send text to a codex session.";
  expect(screen.getByRole("region", { name: "Reply" })).toHaveTextContent(reason);
  expect(field.getAttribute("aria-describedby")!.split(" ").map((id) => document.getElementById(id)?.textContent).join(" ")).toContain(reason);
});

test("a reply is shown as plain text, never as markup", async () => {
  const hostile = '<img src=x onerror="alert(1)"> **bold** <script>alert(2)</script>';
  serve({ messages: [sessionMessage({ text: hostile })] });
  const { container } = renderWithProviders("/sessions/s1");

  expect(await screen.findByText(hostile)).toBeInTheDocument();
  expect(container.querySelector("img, script, strong")).toBeNull();
});

test("a long reply is cut until Show more is pressed", async () => {
  const long = Array.from({ length: 8 }, (_, i) => `line ${i + 1}`).join("\n");
  serve({ messages: [sessionMessage({ text: long })] });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  const more = await screen.findByRole("button", { name: "Show more" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  await user.click(more);

  expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText(/line 8/)).toBeInTheDocument();
});

test("an answered form is listed as questions and choices, not as JSON", async () => {
  const hostile = "<img src=x> **bold**";
  serve({
    messages: [
      sessionMessage({
        text: 'User answers:\n{\n  "store": "pg",\n  "also": []\n}',
        answers: [
          { question: hostile, answer: ["Postgres", "SQLite"] },
          { question: "Also in this change", answer: [] },
        ],
      }),
    ],
  });
  const { container } = renderWithProviders("/sessions/s1");

  const item = within(await screen.findByRole("list", { name: /^Replies sent/ })).getByRole("listitem");
  expect(within(item).getAllByRole("term").map((el) => el.textContent)).toEqual([hostile, "Also in this change"]);
  expect(within(item).getAllByRole("definition").map((el) => el.textContent)).toEqual(["Postgres", "SQLite", "Nothing chosen"]);
  expect(item).not.toHaveTextContent("User answers");
  expect(within(item).getByRole("button", { name: "Cancel reply: Postgres, SQLite" })).toBeInTheDocument();
  expect(container.querySelector("img, strong")).toBeNull();
});

test("a long form's answers are cut to four until asked for", async () => {
  const answers = Array.from({ length: 6 }, (_, i) => ({ question: `Question ${i + 1}`, answer: ["Yes"] }));
  serve({ messages: [sessionMessage({ answers })] });
  renderWithProviders("/sessions/s1");
  const user = userEvent.setup();

  const list = within(await screen.findByRole("list", { name: /^Replies sent/ }));
  expect(list.getAllByRole("term")).toHaveLength(4);
  await user.click(list.getByRole("button", { name: "Show all 6 answers" }));
  expect(list.getAllByRole("term")).toHaveLength(6);
  await user.click(list.getByRole("button", { name: "Show less" }));
  expect(list.getAllByRole("term")).toHaveLength(4);
});

test("a list that cannot be read says so, and sending is still possible", async () => {
  serve({ routes: { "GET /api/sessions/s1/messages": () => json(500, { detail: "database is down" }) } });
  renderWithProviders("/sessions/s1");

  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the replies");
  expect(await box()).toBeEnabled();
});

describe("on the task page", () => {
  function taskRoutes(overrides: Parameters<typeof routeFetch>[0] = {}) {
    return serve({
      routes: {
        "GET /api/tasks/t1/assignments": () => json(200, [lease({ outcome: null })]),
        ...overrides,
      },
    });
  }

  test("a task held by a session shows the reply card and links the session", async () => {
    taskRoutes({
      "GET /api/tasks/t1": () => json(200, task({ status: "in_progress", assignment: lease() })),
    });
    renderWithProviders("/tasks/t1");

    expect(await screen.findByRole("heading", { name: "Reply" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Your reply" })).toBeInTheDocument();
    for (const link of screen.getAllByRole("link", { name: "s1" })) {
      expect(link).toHaveAttribute("href", "/sessions/s1");
    }
  });

  test("a reply sent from the task page goes to the session that holds it", async () => {
    const { fetchMock } = taskRoutes({
      "GET /api/tasks/t1": () => json(200, task({ status: "in_progress", assignment: lease() })),
    });
    renderWithProviders("/tasks/t1");
    const user = userEvent.setup();

    await user.type(await screen.findByRole("textbox", { name: "Your reply" }), "carry on");
    await user.click(screen.getByRole("button", { name: "Send reply" }));

    await waitFor(() => expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(1));
  });

  test("a review task offers the reply card for the session of its latest attempt", async () => {
    const { fetchMock } = taskRoutes({
      "GET /api/tasks/t1": () => json(200, task({ status: "review", assignment: null })),
      "GET /api/tasks/t1/assignments": () => json(200, [lease({ outcome: "review" })]),
    });
    renderWithProviders("/tasks/t1");
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Reply" })).toBeInTheDocument();
    expect(screen.getByText(/session of the latest attempt/)).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Your reply" }), "please add tests");
    await user.click(screen.getByRole("button", { name: "Send reply" }));
    await waitFor(() => expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(1));
  });

  test("a task nobody ever held shows no reply card", async () => {
    taskRoutes({
      "GET /api/tasks/t1": () => json(200, task({ status: "queued", assignment: null })),
      "GET /api/tasks/t1/assignments": () => json(200, []),
    });
    renderWithProviders("/tasks/t1");

    expect(await screen.findByRole("heading", { name: "Brief" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Reply" })).not.toBeInTheDocument();
  });
});

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));

  test("Reply on the callout opens a sheet with the box and one Send; a sent reply closes it", async () => {
    const { fetchMock } = serve({ status: "waiting" });
    renderWithProviders("/sessions/s1");
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Reply" }));
    const sheet = await screen.findByRole("dialog", { name: /^Reply to / });
    await user.type(within(sheet).getByRole("textbox", { name: "Your reply" }), "Not against staging yet.");
    await user.click(within(sheet).getByRole("button", { name: "Send reply" }));

    await waitFor(() => expect(posts(fetchMock, "/api/sessions/s1/messages")).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // The reply is in the list that stays behind the sheet.
    expect(await screen.findByText("Not against staging yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reply" })).toHaveFocus();
  });

  test("a working session has no callout: the Replies card carries the Reply button", async () => {
    serve({ status: "working" });
    renderWithProviders("/sessions/s1");

    const section = await screen.findByRole("region", { name: "Replies sent" });
    expect(within(section).getByRole("button", { name: "Reply" })).toBeInTheDocument();
  });

  test("when replies are off the Reply button is unavailable, stays focusable and its description is the reason", async () => {
    serve({ status: "waiting", detail: { can_reply: false, reply_blocked: "directives_off" } });
    renderWithProviders("/sessions/s1");

    const reply = await screen.findByRole("button", { name: "Reply" });
    expect(reply).toHaveAttribute("aria-disabled", "true");
    expect(reply).not.toBeDisabled();
    expect(reply).toHaveAccessibleDescription("Replies to sessions are switched off in this Beacon.");
    await userEvent.click(reply);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
