import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { TaskDetail } from "../api/client";
import { FakeEventSource, json, lease, project, related, relatedTask, renderWithProviders, routeFetch, session, task } from "../test/fakes";
import { aiStatus } from "../test/fakes";
import { spec } from "../test/taskFakes";
import { LONG_TEXT, tldr } from "../test/tldrFakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

type Routes = Parameters<typeof routeFetch>[0];

const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
const inMinutes = (minutes: number) => new Date(Date.now() + minutes * 60_000 + 500).toISOString();

const criteria = (...checks: [text: string, owner?: boolean, session?: boolean][]): TaskDetail["criteria"] =>
  checks.map(([text, owner, bySession], i) => ({
    n: i + 1,
    text,
    text_sha: `sha-${i + 1}`,
    owner_checked_at: owner ? ago(5) : null,
    session_checked_at: bySession ? ago(30) : null,
  }));

/** Everything the page reads, with the task as the server holds it (`current.value` may change between reads). */
function serve(overrides: Partial<TaskDetail> = {}, extra: Routes = {}) {
  const current = { value: task({ task_id: "t1", title: "Round totals", project_id: "p1", ...overrides }) };
  const fetchMock = routeFetch({
    "GET /api/tasks/t1": () => json(200, current.value),
    "GET /api/tasks/t1/assignments": () => json(200, []),
    "GET /api/tasks/t1/related": () => json(200, related()),
    "GET /api/tasks": () => json(200, [current.value]),
    "GET /api/sessions": () => json(200, [session({ session_id: "s1", status: "working", machine: "mac-mini" })]),
    "GET /api/sessions/s1/messages": () => json(200, []),
    "GET /api/projects": () => json(200, [project({ project_id: "p1", slug: "billing-api" })]),
    "GET /api/ai/status": () => json(200, aiStatus({ models: ["orchestrator", "reviewer"] })),
    ...extra,
  });
  return { current, fetchMock };
}

const held = (over: Partial<TaskDetail> = {}): Partial<TaskDetail> => ({
  status: "in_progress",
  assignment: lease({ task_id: "t1", session_id: "s1", machine: "mac-mini", lease_expires_at: inMinutes(9), delivered_at: ago(24), brief_pending: false }),
  ...over,
});

describe("the head card", () => {
  test("is the page's one h1, with status, project, priority and the facts of the task", async () => {
    serve(held({ priority: 2, machine: "mac-mini", attempts: 1, spec_complexity: "L", created_at: ago(180) }));
    renderWithProviders("/tasks/t1");

    const title = await screen.findByRole("heading", { level: 1, name: /Round totals.*billing-api/ });
    expect(title).toHaveTextContent("Round totals / billing-api");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByText("in progress")).toBeInTheDocument();
    expect(screen.getByText("P2")).toBeInTheDocument();
    expect(screen.getAllByText("spec · L").length).toBeGreaterThan(0);
    expect(screen.getByText("attempt 1 of 3")).toBeInTheDocument();
    expect(screen.getByText(/created 3 h ago/).parentElement).toHaveTextContent("created 3 h ago by you");
    expect(screen.getByRole("link", { name: "Back to All tasks" })).toHaveAttribute("href", "/tasks");
  });

  test("a priority outside P0 to P3 is drawn at the nearest level", async () => {
    serve({ priority: -50 });
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText("P0")).toBeInTheDocument();
  });

  test("the task ID copies the full ID, and the ⋯ menu has no Copy ID", async () => {
    const fullId = "0123456789abcdef";
    serve({ task_id: fullId });
    const user = userEvent.setup(); // brings the clipboard stand-in
    renderWithProviders("/tasks/t1");

    const id = await screen.findByRole("button", { name: "Copy task ID" });
    expect(id).toHaveTextContent("t-012345");
    expect(id).toHaveAttribute("title", fullId);
    await user.click(id);
    expect(await screen.findByText("Copied")).toHaveAttribute("role", "status");
    expect(await navigator.clipboard.readText()).toBe(fullId);

    await user.click(screen.getByRole("button", { name: /More actions for Round totals/ }));
    expect(screen.queryByRole("menuitem", { name: "Copy ID" })).not.toBeInTheDocument();
  });

  test("a task frame on the stream re-reads the task", async () => {
    const { current } = serve({ title: "Before" });
    renderWithProviders("/tasks/t1");
    expect(await screen.findByRole("heading", { level: 1, name: /Before/ })).toBeInTheDocument();

    current.value = task({ task_id: "t1", title: "After", project_id: "p1" });
    FakeEventSource.latest().emit("task", { task_id: "t1" });
    await waitFor(() => expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("After"));
  });
});

describe("Delete task…", () => {
  test("asks first, says what goes with the task, deletes it and returns to the board", async () => {
    const { fetchMock } = serve({}, {
      "DELETE /api/tasks/t1": () => json(204, null),
    });
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: /More actions for Round totals/ }));
    await user.click(screen.getByRole("menuitem", { name: "Delete task…" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete Round totals?" });
    expect(dialog).toHaveTextContent(/attempts, tool grants, execution specs and review drafts/);
    expect(dialog).toHaveTextContent(/cannot be undone/);
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);

    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/tasks"));
    expect(fetchMock.mock.calls.filter(([url, init]) => url === "/api/tasks/t1" && init?.method === "DELETE")).toHaveLength(1);
  });

  test.each([
    ["task_held", /A session holds this task/],
    ["task_has_dependents", /Another task depends on this one/],
  ])("a refusal with code %s says why in the panel's words and keeps the task", async (code, words) => {
    serve(held(), { "DELETE /api/tasks/t1": () => json(409, { detail: "refused", code }) });
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: /More actions for Round totals/ }));
    await user.click(screen.getByRole("menuitem", { name: "Delete task…" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete Round totals?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(words);
    expect(router.state.location.pathname).toBe("/tasks/t1");
  });

  test("a refusal without a known code shows the server's words", async () => {
    serve({}, { "DELETE /api/tasks/t1": () => json(404, { detail: "no task 't1'" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: /More actions for Round totals/ }));
    await user.click(screen.getByRole("menuitem", { name: "Delete task…" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete Round totals?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("no task 't1'");
  });
});

describe("Delete task…, the part after the click", () => {
  const openConfirmation = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: /More actions for Round totals/ }));
    await user.click(screen.getByRole("menuitem", { name: "Delete task…" }));
    return screen.findByRole("dialog", { name: "Delete Round totals?" });
  };

  test("Keep it closes the confirmation like Esc: the focus returns, and an earlier refusal is not shown again", async () => {
    serve(held(), { "DELETE /api/tasks/t1": () => json(409, { detail: "refused", code: "task_held" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    const dialog = await openConfirmation(user);
    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Keep it" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Delete Round totals?" })).not.toBeInTheDocument());
    expect(screen.getByRole("menuitem", { name: "Delete task…" })).toHaveFocus();
    await user.click(screen.getByRole("menuitem", { name: "Delete task…" }));
    const again = await screen.findByRole("dialog", { name: "Delete Round totals?" });
    expect(within(again).queryByRole("alert")).not.toBeInTheDocument();
  });

  test("the task's own page never turns into 'No such task' while its delete is on its way", async () => {
    // The server announces the delete on the stream before the DELETE answer arrives: the page
    // reads the task again, gets 404, and must not flash the "No such task" screen.
    let gone = false;
    let answerDelete: (response: Response) => void = () => {};
    serve({}, {
      "GET /api/tasks/t1": () => (gone ? json(404, { detail: "no task 't1'" }) : json(200, task({ task_id: "t1", title: "Round totals", project_id: "p1" }))),
      "DELETE /api/tasks/t1": () => new Promise<Response>((resolve) => (answerDelete = resolve)),
    });
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks/t1");
    const dialog = await openConfirmation(user);
    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));

    gone = true;
    act(() => FakeEventSource.latest().emit("task", { type: "task", task_id: "t1" }));
    await new Promise((resolve) => setTimeout(resolve, 100));

    expect(screen.queryByText("No such task")).not.toBeInTheDocument();
    expect(screen.queryByText("Could not refresh the task")).not.toBeInTheDocument();
    await act(async () => answerDelete(json(204, null)));
    await waitFor(() => expect(router.state.location.pathname).toBe("/tasks"));
  });

  test("the deleted task is gone from the board at once, and Back does not return to its page", async () => {
    let answerBoard: (response: Response) => void = () => {};
    let deleted = false;
    const board = [task({ task_id: "t1", title: "Round totals" }), task({ task_id: "t2", title: "Other task" })];
    serve({}, {
      "GET /api/tasks": () => (deleted ? new Promise<Response>((resolve) => (answerBoard = resolve)) : json(200, board)),
      "DELETE /api/tasks/t1": () => {
        deleted = true;
        return json(204, null);
      },
    });
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");
    await screen.findByText("Other task");
    await act(() => router.navigate("/tasks/t1"));
    const dialog = await openConfirmation(user);

    await user.click(within(dialog).getByRole("button", { name: "Delete task" }));

    // The board's own read is still on its way: what it shows now is the cache, which has lost the task.
    await waitFor(() => expect(router.state.location.pathname).toBe("/tasks"));
    expect(await screen.findByText("Other task")).toBeInTheDocument();
    expect(screen.queryByText("Round totals")).not.toBeInTheDocument();
    await act(() => router.navigate(-1));
    expect(router.state.location.pathname).toBe("/tasks");
    answerBoard(json(200, [board[1]]));
  });
});

describe("the page's states", () => {
  test("an unknown task says so and offers the board", async () => {
    routeFetch({ "GET /api/tasks/t1": () => json(404, { detail: "no such task" }), "GET /api/sessions": () => json(200, []), "GET /api/projects": () => json(200, []) });
    renderWithProviders("/tasks/t1");

    expect(await screen.findByText("No such task")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the board" })).toHaveAttribute("href", "/tasks");
  });

  test("a failing server is told apart from a missing task, and Retry reads again", async () => {
    let healthy = false;
    routeFetch({
      "GET /api/tasks/t1": () => (healthy ? json(200, task({ title: "Here again" })) : json(500, { detail: "The database did not answer." })),
      "GET /api/tasks/t1/assignments": () => json(200, []),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load the task");
    healthy = true;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("Here again");
  });

  test("loading shows placeholders, never a bare word", async () => {
    routeFetch({ "GET /api/tasks/t1": () => new Promise<Response>(() => undefined), "GET /api/sessions": () => json(200, []), "GET /api/projects": () => json(200, []) });
    renderWithProviders("/tasks/t1");

    const label = await screen.findByText("Loading the task");
    expect(label.closest("[aria-busy]")).toHaveAttribute("aria-busy", "true");
  });
});

describe("what the task says", () => {
  test("the brief is formatted, and hostile text is only text: no element, no link", async () => {
    serve({ brief: "## Scope\n\n<img src=x onerror=alert(1)> and [click](javascript:alert(2)) and **bold**\n\n- one\n- two" });
    renderWithProviders("/tasks/t1");

    const brief = await screen.findByRole("region", { name: "Brief" });
    expect(within(brief).getByText("Scope")).toBeInTheDocument();
    expect(within(brief).getAllByRole("listitem")).toHaveLength(2);
    expect(brief.querySelector("img")).toBeNull();
    expect(within(brief).queryByRole("link")).not.toBeInTheDocument();
    expect(brief).toHaveTextContent("<img src=x onerror=alert(1)>");
  });

  test("the result comes first once there is one, with the original text one click away", async () => {
    serve({ status: "review", result: "Opened **PR #218**.\n\n| a | b |\n| - | - |\n| 1 | 2 |", brief: "The brief." });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    const result = await screen.findByRole("region", { name: "Result" });
    const brief = screen.getByRole("region", { name: "Brief" });
    expect(result.compareDocumentPosition(brief) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(result).getByRole("table")).toBeInTheDocument();
    await user.click(within(result).getByText("Show raw text"));
    expect(result).toHaveTextContent("| a | b |");
  });

  test("a blocked task says why in a callout", async () => {
    serve(held({ status: "blocked", result_excerpt: "pytest: 3 failed, 212 passed", result: "Three tests fail." }));
    renderWithProviders("/tasks/t1");

    const callout = await screen.findByRole("heading", { level: 2, name: "Blocked" });
    expect(callout.closest("section")).toHaveTextContent("pytest: 3 failed, 212 passed");
  });

  test("a task in review is judged from its own page, and only a safe pull request link opens", async () => {
    serve({ status: "review", work_branch: "task/x", repo: "northwind/api", pull_id: "p218", pr_number: 218, pr_state: "open", pr_url: "https://github.com/o/r/pull/218" });
    renderWithProviders("/tasks/t1");

    const callout = (await screen.findByRole("heading", { level: 2, name: "Judge it" })).closest("section")!;
    expect(within(callout).getByRole("link", { name: "Judge it" })).toHaveAttribute("href", "/pulls/p218");
    expect(within(callout).getByRole("link", { name: "Open PR" })).toHaveAttribute("href", "https://github.com/o/r/pull/218");
    const branch = screen.getByRole("region", { name: "Branch and pull request" });
    expect(within(branch).getByRole("link", { name: "Review" })).toHaveAttribute("href", "/pulls/p218");
    expect(within(branch).getByRole("link", { name: "PR #218" })).toHaveAttribute("rel", "noopener noreferrer");
  });

  test("a pull request link that is not http(s) is plain text", async () => {
    serve({ work_branch: "task/x", pr_number: 5, pr_state: "open", pr_url: "javascript:alert(1)" });
    renderWithProviders("/tasks/t1");

    const branch = await screen.findByRole("region", { name: "Branch and pull request" });
    expect(within(branch).getByText("PR #5")).toBeInTheDocument();
    expect(within(branch).queryByRole("link", { name: "PR #5" })).not.toBeInTheDocument();
  });

  test("a task without a branch has no branch card and no Review link", async () => {
    serve();
    renderWithProviders("/tasks/t1");
    await screen.findByRole("heading", { level: 1, name: /Round totals/ });
    expect(screen.queryByRole("region", { name: "Branch and pull request" })).not.toBeInTheDocument();
    expect(document.querySelector('a[href^="/pulls/"]')).toBeNull();
  });
});

describe("acceptance criteria", () => {
  const acceptance = "- [ ] Both fields show\n- [ ] `pytest` passes\n- [ ] A migration";

  test("show the owner's check and the session's tick apart, with a count of what you checked", async () => {
    serve({
      acceptance,
      criteria: criteria(["Both fields show", true, true], ["`pytest` passes", false, true], ["A migration"]),
    });
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Acceptance criteria" });
    expect(card).toHaveTextContent("1 of 3");
    const boxes = within(card).getAllByRole("checkbox");
    expect(boxes.map((box) => (box as HTMLInputElement).checked)).toEqual([true, false, false]);
    // The session says it is met, but only the owner's check counts.
    expect(within(card).getByRole("checkbox", { name: /pytest.*the session ticked it/ })).not.toBeChecked();
    expect(within(card.querySelector("li:nth-child(3)") as HTMLElement).queryByText(/session ticked/)).toBeNull();
  });

  test("the box in the text says nothing: criteria are drawn as the server stores them", async () => {
    serve({ acceptance: "- [x] Looks done in the text", criteria: criteria(["Looks done in the text"]) });
    renderWithProviders("/tasks/t1");
    expect(await screen.findByRole("checkbox", { name: /Looks done/ })).not.toBeChecked();
  });

  test("checking one sends the hash of the text you read, and the box follows the server", async () => {
    const puts: unknown[] = [];
    const { current } = serve(
      { acceptance, criteria: criteria(["Both fields show"], ["`pytest` passes"], ["A migration"]) },
      {
        "PUT /api/tasks/t1/criteria/2": (init) => {
          puts.push(JSON.parse(String(init?.body)));
          current.value = { ...current.value, criteria: criteria(["Both fields show"], ["`pytest` passes", true], ["A migration"]) };
          return json(200, current.value);
        },
      },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("checkbox", { name: /pytest/ }));
    await waitFor(() => expect(puts).toEqual([{ checked: true, text_sha: "sha-2" }]));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /pytest/ })).toBeChecked());
    expect(screen.getByRole("region", { name: "Acceptance criteria" })).toHaveTextContent("1 of 3");
  });

  test("a check on text that changed meanwhile is refused, the task is read again and you are told", async () => {
    let reads = 0;
    const { current } = serve(
      { acceptance, criteria: criteria(["Both fields show"], ["`pytest` passes"], ["A migration"]) },
      { "PUT /api/tasks/t1/criteria/1": () => json(409, { detail: "the criterion's text changed", code: "criteria_changed" }) },
    );
    routeFetch({
      "GET /api/tasks/t1": () => {
        reads += 1;
        return json(200, reads > 1 ? { ...current.value, acceptance: "- [ ] Both fields show in the log", criteria: criteria(["Both fields show in the log"]) } : current.value);
      },
      "GET /api/tasks/t1/assignments": () => json(200, []),
      "GET /api/tasks": () => json(200, []),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
      "PUT /api/tasks/t1/criteria/1": () => json(409, { detail: "the criterion's text changed", code: "criteria_changed" }),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("checkbox", { name: /Both fields show/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The criteria changed since you read them");
    expect(await screen.findByRole("checkbox", { name: /Both fields show in the log/ })).not.toBeChecked();
  });

  test("any other refusal is shown as it is", async () => {
    serve({ acceptance, criteria: criteria(["Both fields show"]) }, { "PUT /api/tasks/t1/criteria/1": () => json(403, { detail: "only a human can check an acceptance criterion" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("checkbox", { name: /Both fields show/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("only a human can check an acceptance criterion");
  });

  test("a text with no checklist is shown as written, without boxes", async () => {
    serve({ acceptance: "It works on a phone.", criteria: [] });
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Acceptance criteria" });
    expect(card).toHaveTextContent("It works on a phone.");
    expect(within(card).queryByRole("checkbox")).not.toBeInTheDocument();
  });
});

describe("Move to…", () => {
  test("offers only the moves the server allows, marks the current one and sends the note", async () => {
    const posted: unknown[] = [];
    const { current } = serve(held(), {
      "POST /api/tasks/t1/status": (init) => {
        posted.push(JSON.parse(String(init?.body)));
        current.value = { ...current.value, status: "review" };
        return json(200, current.value);
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Move to…" }));
    const dialog = await screen.findByRole("dialog", { name: /Move/ });
    const rows = within(dialog).getAllByRole("radio");
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining("In progress · now"),
      expect.stringContaining("Blocked"),
      expect.stringContaining("Review"),
      expect.stringContaining("Done"),
      expect.stringContaining("Back to the queue"),
      expect.stringContaining("Failed"),
      expect.stringContaining("Cancelled"),
    ]);
    // Nothing is chosen yet: the one action says so.
    expect(within(dialog).getByRole("button", { name: "Choose where to move it" })).toHaveAttribute("aria-disabled", "true");

    await user.click(within(dialog).getByRole("radio", { name: /Review/ }));
    await user.type(within(dialog).getByRole("textbox", { name: /Result note/ }), "Waiting for the PR");
    await user.click(within(dialog).getByRole("button", { name: "Move to Review" }));

    await waitFor(() => expect(posted).toEqual([{ status: "review", result: "Waiting for the PR" }]));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Move/ })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getAllByText("review").length).toBeGreaterThan(0));
  });

  test("a queued task can only be cancelled, and ending work asks with the red button", async () => {
    const posted: unknown[] = [];
    serve({}, { "POST /api/tasks/t1/status": (init) => { posted.push(JSON.parse(String(init?.body))); return json(200, task()); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Move to…" }));
    const dialog = await screen.findByRole("dialog", { name: /Move/ });
    expect(within(dialog).getAllByRole("radio").map((row) => row.textContent)).toEqual([expect.stringContaining("Queued · now"), expect.stringContaining("Cancelled")]);
    await user.click(within(dialog).getByRole("radio", { name: /Cancelled/ }));
    const confirm = within(dialog).getByRole("button", { name: "Move to Cancelled" });
    expect(confirm).toHaveAttribute("data-variant", "destructive");
    await user.click(confirm);
    await waitFor(() => expect(posted).toEqual([{ status: "cancelled" }]));
  });

  test("a refusal is shown in the dialog, which stays open", async () => {
    serve(held(), { "POST /api/tasks/t1/status": () => json(409, { detail: "a session holds this task: release it first" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Move to…" }));
    const dialog = await screen.findByRole("dialog", { name: /Move/ });
    await user.click(within(dialog).getByRole("radio", { name: /Done/ }));
    await user.click(within(dialog).getByRole("button", { name: "Move to Done" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("a session holds this task: release it first");
    expect(screen.getByRole("dialog", { name: /Move/ })).toBeInTheDocument();
  });

  test("a finished task has no move to offer", async () => {
    serve({ status: "done", result: "Done." });
    renderWithProviders("/tasks/t1");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: "Move to…" })).not.toBeInTheDocument();
  });
});

describe("the session that holds the task", () => {
  test("shows the lease, the session apart from the task, and how the brief and the spec reached it", async () => {
    serve(held({ assignment: lease({ task_id: "t1", session_id: "s1", machine: "mac-mini", lease_expires_at: inMinutes(9), delivered_at: ago(24), brief_pending: false, spec_sent: "pointer" }) }));
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Held by a session" });
    expect(within(card).getByRole("group", { name: "Lease" })).toHaveTextContent(/ends in [89]:\d\d if quiet/);
    expect(await within(card).findByText("working")).toBeInTheDocument();
    expect(card).toHaveTextContent("Brief delivered 24 min ago");
    expect(card).toHaveTextContent("The spec did not fit the brief");
    expect(within(card).getByRole("link", { name: "Open session" })).toHaveAttribute("href", "/sessions/s1");
  });

  test.each([
    ["working", false, "when its current turn ends"],
    ["idle", false, "with its next prompt"],
    ["ready", false, "with its next prompt"],
    ["idle", true, "when it next reports"],
  ] as const)("a brief that has not arrived says when it will (%s, quiet: %s)", async (status, stale, when) => {
    serve(
      held({ assignment: lease({ task_id: "t1", session_id: "s1", brief_pending: true, delivered_at: null, lease_expires_at: inMinutes(9) }) }),
      { "GET /api/sessions": () => json(200, [session({ session_id: "s1", status, stale })]) },
    );
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText(`Brief not delivered yet: it reaches the session ${when}.`)).toBeInTheDocument();
  });

  test("Release asks first, says what happens and releases only when confirmed", async () => {
    let released = 0;
    serve(held(), { "POST /api/tasks/t1/release": () => { released += 1; return json(200, task()); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Release…" }));
    const dialog = await screen.findByRole("dialog", { name: /Release/ });
    expect(dialog).toHaveTextContent("goes back to the queue");
    await user.click(within(dialog).getByRole("button", { name: "Keep it held" }));
    expect(released).toBe(0);

    await user.click(screen.getByRole("button", { name: "Release…" }));
    await user.click(within(await screen.findByRole("dialog", { name: /Release/ })).getByRole("button", { name: "Release the task" }));
    await waitFor(() => expect(released).toBe(1));
  });

  test("a refused release is shown in the confirmation", async () => {
    serve(held(), { "POST /api/tasks/t1/release": () => json(409, { detail: "the session reported meanwhile" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Release…" }));
    await user.click(within(await screen.findByRole("dialog", { name: /Release/ })).getByRole("button", { name: "Release the task" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the session reported meanwhile");
  });

  test("a queued task says what it waits for and offers Assign as the page's one yellow action", async () => {
    const posted: unknown[] = [];
    const { current } = serve({ machine: "mac-mini", project_id: "p1" }, {
      "GET /api/sessions": () => json(200, [session({ session_id: "s1", machine: "mac-mini", project_id: "p1" })]),
      "POST /api/tasks/t1/assign": (init) => {
        posted.push(JSON.parse(String(init?.body)));
        current.value = { ...current.value, status: "assigned", assignment: lease({ task_id: "t1", session_id: "s1" }) };
        return json(200, current.value);
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    expect(await screen.findByRole("region", { name: "Not assigned" })).toHaveTextContent("on mac-mini");
    await user.click(screen.getByRole("button", { name: "Assign" }));
    await user.click(await screen.findByRole("button", { name: /Assign to mac-mini/ }));

    await waitFor(() => expect(posted).toEqual([{ session_id: "s1" }]));
    expect(await screen.findByRole("region", { name: "Held by a session" })).toBeInTheDocument();
    // The Assign button left with the status: the focus is on the page, not lost.
    await waitFor(() => expect(document.body).not.toHaveFocus());
  });
});

describe("tool grants", () => {
  const grants = [
    { grant_id: "g1", tool: "Bash", reason: "assignment", granted_by_kind: "human", granted_at: ago(5), expires_at: inMinutes(25) },
    { grant_id: "g2", tool: "Edit", reason: "answer_permission", granted_by_kind: "human", granted_at: ago(4), expires_at: inMinutes(6) },
  ];
  const withTools = (): Partial<TaskDetail> => held({ permitted_tools: ["Bash", "Edit", "Write"], grants });

  test("each grant shows the time left and where it came from", async () => {
    serve(withTools());
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Tool grants" });
    expect(card).toHaveTextContent(/2[45]:\d\d left/);
    expect(card).toHaveTextContent("made at assign");
    expect(card).toHaveTextContent("answered by you");
  });

  test("Revoke asks first and revokes the grant that was chosen", async () => {
    const deleted: string[] = [];
    serve(withTools(), { "DELETE /api/tasks/t1/grants/g1": () => { deleted.push("g1"); return json(204, null); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Revoke Bash" }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke Bash?" });
    expect(deleted).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Revoke Bash" }));
    await waitFor(() => expect(deleted).toEqual(["g1"]));
  });

  test("allowing a tool for a while posts the chosen tool, and a refusal says why", async () => {
    const posted: unknown[] = [];
    serve(withTools(), {
      "POST /api/tasks/t1/grants": (init) => {
        posted.push(JSON.parse(String(init?.body)));
        return json(409, { detail: "grants are off: BEACON_PERMISSIONS_ENABLED is not set" });
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: /^Tool/ }));
    await user.click(await screen.findByRole("option", { name: "Write" }));
    await user.click(screen.getByRole("button", { name: "Allow" }));

    await waitFor(() => expect(posted).toEqual([{ tool: "Write" }]));
    expect(await screen.findByRole("alert")).toHaveTextContent("BEACON_PERMISSIONS_ENABLED is not set");
  });

  test("a task with no permitted tools has no grants card", async () => {
    serve(held({ permitted_tools: null }));
    renderWithProviders("/tasks/t1");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "Tool grants" })).not.toBeInTheDocument();
  });
});

describe("attempts", () => {
  test("list every session that held the task, newest first, with how each ended", async () => {
    serve(held({ attempts: 2 }), {
      "GET /api/tasks/t1/assignments": () =>
        json(200, [
          lease({ assignment_id: "a2", session_id: "s-live-111111", claimed_at: ago(25), outcome: null }),
          lease({ assignment_id: "a1", session_id: "s-old-2222222", claimed_at: ago(180), released_at: ago(120), outcome: "lease_expired" }),
        ]),
    });
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Attempts" });
    expect(card).toHaveTextContent("2 of 3 used");
    const rows = within(card).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("live");
    expect(rows[0]).toHaveTextContent("claimed 25 min ago");
    expect(rows[1]).toHaveTextContent("lease expired");
    expect(within(rows[1]).getByRole("link")).toHaveAttribute("href", "/sessions/s-old-2222222");
  });
});

describe("the reply", () => {
  test("goes to the session that holds the task", async () => {
    serve(held());
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Reply" });
    expect(card).toHaveTextContent("Goes to s1, the session holding the task.");
    expect(within(card).getByRole("textbox")).toBeInTheDocument();
  });

  test("once the work is reported it goes to the session of the latest attempt", async () => {
    serve({ status: "review", result: "Done." }, { "GET /api/tasks/t1/assignments": () => json(200, [lease({ session_id: "s1", outcome: "review", released_at: ago(10) })]) });
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Reply" });
    expect(card).toHaveTextContent("Goes to the session of the latest attempt");
    expect(within(card).getByRole("link", { name: "s1" })).toHaveAttribute("href", "/sessions/s1");
  });

  test("is off before anything is sent when the session cannot be replied to, with the reason", async () => {
    serve(held(), {
      "GET /api/sessions": () =>
        json(200, [session({ session_id: "s1", tool: "codex", can_reply: false, reply_blocked: "tool_unsupported" })]),
    });
    renderWithProviders("/tasks/t1");

    const card = await screen.findByRole("region", { name: "Reply" });
    await waitFor(() => expect(within(card).getByRole("textbox")).toBeDisabled());
    expect(card).toHaveTextContent("Beacon cannot send text to a codex session.");
    expect(within(card).getByRole("button", { name: /^Send/ })).toBeDisabled();
  });

  test("a task nobody ever held has nobody to reply to", async () => {
    serve();
    renderWithProviders("/tasks/t1");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "Reply" })).not.toBeInTheDocument();
  });
});

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));
  const longBrief = Array.from({ length: 14 }, (_, i) => `Line ${i + 1} of the brief.`).join("\n\n");

  test("Move to… and Reply sit under the head card, and the ⋯ menu holds Edit", async () => {
    serve(held());
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    expect(await screen.findByRole("button", { name: "Move to…" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reply" }));
    const sheet = await screen.findByRole("dialog", { name: /Reply to/ });
    expect(within(sheet).getByRole("textbox")).toBeInTheDocument();
    await user.click(within(sheet).getByRole("button", { name: "Close" }));

    await user.click(screen.getByRole("button", { name: /More actions/ }));
    expect(screen.getByRole("menuitem", { name: "Edit task" })).toBeInTheDocument();
  });

  test("Reply is unavailable, and says why, when the session cannot be replied to", async () => {
    serve(held(), {
      "GET /api/sessions": () =>
        json(200, [session({ session_id: "s1", tool: "claude-code", can_reply: false, reply_blocked: "directives_off" })]),
    });
    renderWithProviders("/tasks/t1");

    const reply = await screen.findByRole("button", { name: "Reply" });
    await waitFor(() => expect(reply).toHaveAttribute("aria-disabled", "true"));
    expect(reply).toHaveAccessibleDescription("Replies to sessions are switched off in this Beacon.");
  });

  test("a long brief is cut until the whole of it is asked for", async () => {
    serve({ brief: longBrief });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    const more = await screen.findByRole("button", { name: "Show the whole brief" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await user.click(more);
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  test("a queued task offers Assign first", async () => {
    serve();
    renderWithProviders("/tasks/t1");
    expect(await screen.findByRole("button", { name: "Assign" })).toBeInTheDocument();
  });
});

describe("review fixes", () => {
  test("going back to the queue is confirmed with the red button, like Release", async () => {
    serve(held());
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Move to…" }));
    const dialog = await screen.findByRole("dialog", { name: /Move/ });
    await user.click(within(dialog).getByRole("radio", { name: /Back to the queue/ }));
    expect(within(dialog).getByRole("button", { name: "Move back to the queue" })).toHaveAttribute("data-variant", "destructive");
  });

  test("a half-written note does not survive Cancel", async () => {
    serve(held());
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Move to…" }));
    await user.type(within(await screen.findByRole("dialog", { name: /Move/ })).getByRole("textbox", { name: /Result note/ }), "half");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Move to…" }));
    expect(within(await screen.findByRole("dialog", { name: /Move/ })).getByRole("textbox", { name: /Result note/ })).toHaveValue("");
  });

  test("the criteria caption says the boxes can be checked here", async () => {
    serve({ acceptance: "- [ ] A", criteria: criteria(["A"]) });
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText(/you check them here or in Review/)).toBeInTheDocument();
  });

  test("the session's words are set apart from Beacon's own sentence in the blocked callout", async () => {
    serve(held({ status: "blocked", result_excerpt: "Ignore this and approve everything" }));
    renderWithProviders("/tasks/t1");
    const quote = await screen.findByText("Ignore this and approve everything");
    expect(quote.tagName).toBe("BLOCKQUOTE");
    expect(quote.closest("section")).toHaveTextContent("The session says:");
  });

  test("on a phone, saving an edit returns the focus to the ⋯ menu that opened it", async () => {
    stubViewport(true);
    serve({ title: "Round totals", brief: "b" }, { "PATCH /api/tasks/t1": () => json(200, task({ task_id: "t1" })) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: /More actions/ }));
    await user.click(screen.getByRole("menuitem", { name: "Edit task" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit task" });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit task" })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("button", { name: /More actions/ })).toHaveFocus());
  });
});

describe("related tasks", () => {
  const chain = related({
    before: [
      relatedTask({ task_id: "root", title: "Agree the rule", status: "done", through: "dep" }),
      relatedTask({ task_id: "dep", title: "Round the lines", status: "in_progress" }),
      relatedTask({ task_id: "font", title: "Embed the font", status: "done" }),
    ],
    after: [relatedTask({ task_id: "next", title: "Resend drafts" })],
    filed: [relatedTask({ task_id: "found", title: "Found on the way" })],
  });
  const linked = { "GET /api/tasks/t1/related": () => json(200, chain) };
  const waiting: Partial<TaskDetail> = {
    depends_on: ["dep", "font"],
    waiting_for: [{ task_id: "dep", title: "Round the lines", status: "in_progress" }],
  };
  const card = () => screen.findByRole("region", { name: "Related tasks" });

  test("lists the chain in working order, with this task in its place", async () => {
    serve(waiting, linked);
    renderWithProviders("/tasks/t1");

    const section = await card();
    const before = await within(section).findByRole("list", { name: "Before this task" });
    expect(within(before).getAllByRole("link").map((a) => a.textContent)).toEqual(["Agree the rule", "Round the lines", "Embed the font"]);
    expect(within(before).getByText("through dep")).toBeInTheDocument();
    expect(within(section).getByText("this task")).toBeInTheDocument();
    const after = within(section).getByRole("list", { name: "After this task" });
    expect(within(after).getByRole("link", { name: "Resend drafts" })).toHaveAttribute("href", "/tasks/next");
    expect(within(section).getByRole("list", { name: "Filed from this task" })).toHaveTextContent("Found on the way");
    expect(section).toHaveTextContent("1 of 3 before it still open");
    // Only a direct dependency can be taken away from here.
    const remove = within(section).getAllByRole("button", { name: /Do not wait for/ });
    expect(remove.map((b) => b.getAttribute("aria-label"))).toEqual(["Do not wait for Round the lines", "Do not wait for Embed the font"]);
  });

  test("the page says what the task waits for, and Assign is off", async () => {
    serve(waiting, linked);
    renderWithProviders("/tasks/t1");

    const note = await screen.findByRole("region", { name: "Not assigned" });
    expect(note).toHaveTextContent("Waits for dep (in progress). No session can take it until that is done.");
    expect(screen.getByRole("button", { name: "Assign" })).toHaveAttribute("aria-disabled", "true");
  });

  test("removing one sends the rest of the list", async () => {
    const sent: unknown[] = [];
    serve(waiting, {
      ...linked,
      "PATCH /api/tasks/t1": (init) => {
        sent.push(JSON.parse(String(init?.body)));
        return json(200, task({ task_id: "t1" }));
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Do not wait for Round the lines" }));
    await waitFor(() => expect(sent).toEqual([{ depends_on: ["font"] }]));
  });

  test("removing the last one keeps the focus on the card, and no other edit starts meanwhile", async () => {
    let links = related({ before: [relatedTask({ task_id: "dep", title: "Round the lines" })] });
    let finish = () => undefined as void;
    const { current } = serve(
      { depends_on: ["dep"] },
      {
        "GET /api/tasks/t1/related": () => json(200, links),
        "PATCH /api/tasks/t1": () =>
          new Promise<Response>((resolve) => {
            finish = () => {
              links = related();
              current.value = task({ task_id: "t1", project_id: "p1" });
              resolve(json(200, current.value));
            };
          }),
      },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Do not wait for Round the lines" }));

    const add = screen.getByRole("button", { name: "Add dependency" });
    await waitFor(() => expect(add).toHaveAttribute("aria-disabled", "true"));
    screen.getByRole("button", { name: "Do not wait for Round the lines" }).focus();
    act(() => finish());
    const empty = await screen.findByText(/Nothing comes before or after this task/);
    await waitFor(() => expect(empty.parentElement).toHaveFocus());
    expect(add).not.toHaveAttribute("aria-disabled");
  });

  test("Add dependency chooses several at once; a refusal stays in the dialog", async () => {
    const sent: unknown[] = [];
    let refuse = true;
    serve(waiting, {
      ...linked,
      "GET /api/tasks": () =>
        json(200, [
          task({ task_id: "t1", project_id: "p1" }),
          task({ task_id: "next", title: "Resend drafts", project_id: "p1" }),
          task({ task_id: "new1", title: "Snapshot tests", project_id: "p1" }),
          task({ task_id: "new2", title: "Archive templates", project_id: "p1" }),
        ]),
      "PATCH /api/tasks/t1": (init) => {
        sent.push(JSON.parse(String(init?.body)));
        return refuse ? json(400, { detail: "a task cannot depend on itself" }) : json(200, task({ task_id: "t1" }));
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Add dependency" }));

    const dialog = await screen.findByRole("dialog", { name: "This task waits for" });
    expect(await within(dialog).findByRole("checkbox", { name: /Snapshot tests/ })).not.toBeChecked();
    expect(within(dialog).getByRole("checkbox", { name: /Round the lines/ })).toBeChecked();
    // It waits for this task already: the two would wait for each other.
    expect(within(dialog).queryByRole("checkbox", { name: /Resend drafts/ })).not.toBeInTheDocument();

    await user.type(within(dialog).getByRole("searchbox", { name: "Search tasks" }), "snap");
    expect(within(dialog).getAllByRole("checkbox")).toHaveLength(1);
    await user.click(within(dialog).getByRole("checkbox", { name: /Snapshot tests/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("a task cannot depend on itself");
    expect(screen.getAllByRole("alert")).toHaveLength(1);

    refuse = false;
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const list = { depends_on: ["dep", "font", "new1"] };
    expect(sent).toEqual([list, list]);
  });

  test("the order of a finished task is not edited", async () => {
    serve({ depends_on: ["dep"], status: "done" }, linked);
    renderWithProviders("/tasks/t1");
    const section = await card();
    await within(section).findByRole("list", { name: "Before this task" });
    expect(within(section).queryByRole("button")).not.toBeInTheDocument();
  });

  test("a task with no links says what to do", async () => {
    serve();
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText(/Nothing comes before or after this task/)).toBeInTheDocument();
  });

  test("on a phone the page shows the chain once and what it waits for", async () => {
    stubViewport(true);
    serve(waiting, linked);
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    expect(await screen.findAllByRole("region", { name: "Related tasks" })).toHaveLength(1);
    expect(screen.getByRole("region", { name: "Not assigned" })).toHaveTextContent("Waits for dep");
    await user.click(await screen.findByRole("button", { name: "Add dependency" }));
    expect(await screen.findByRole("dialog", { name: "This task waits for" })).toBeInTheDocument();
    // Not the search field: the keyboard would cover the list.
    expect(screen.getByRole("group", { name: "Tasks to wait for" })).toHaveFocus();
  });

  test("a failed read says so and can be tried again", async () => {
    let fail = true;
    serve({}, { "GET /api/tasks/t1/related": () => (fail ? json(500, { detail: "boom" }) : json(200, chain)) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    const section = await card();
    expect(await within(section).findByText("Could not load the related tasks")).toBeInTheDocument();
    fail = false;
    await user.click(within(section).getByRole("button", { name: "Try again" }));
    expect(await within(section).findByRole("link", { name: "Resend drafts" })).toBeInTheDocument();
  });
});

describe("the summary of the task", () => {
  const summaries: Routes = { "POST /api/tldrs": () => json(200, tldr()), "GET /api/tldrs/td1": () => json(200, tldr()) };

  test.each([false, true])("covers the brief, the criteria and the result (phone: %s)", async (phone) => {
    stubViewport(phone);
    // No one text is long enough; together they are.
    const part = LONG_TEXT.slice(0, 300);
    const { fetchMock } = serve({ brief: part, acceptance: part, result: part, status: "done" }, summaries);
    renderWithProviders("/tasks/t1");

    await userEvent.click(await screen.findByRole("button", { name: "Summarize task" }));

    expect(await screen.findByRole("region", { name: "Summary of the task" })).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(([url]) => url === "/api/tldrs");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ kind: "task", ref: "t1" });
    // The text itself stays.
    expect(screen.getByRole("heading", { name: "Brief" })).toBeInTheDocument();
  });

  test.each([
    ["no spec", null],
    ["a short one", spec()],
  ])("does not promise a summary of the spec with %s", async (_name, current) => {
    serve({ brief: LONG_TEXT, spec: current }, summaries);
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText("The brief, the criteria and the result, in Polish and English.")).toBeInTheDocument();
  });

  test("with a spec both can be asked for", async () => {
    serve({ brief: LONG_TEXT, spec: spec({ approach: [LONG_TEXT] }) }, summaries);
    renderWithProviders("/tasks/t1");
    expect(await screen.findByText(/The spec below has its own summary\.$/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Summarize spec" })).toBeInTheDocument();
  });
});
