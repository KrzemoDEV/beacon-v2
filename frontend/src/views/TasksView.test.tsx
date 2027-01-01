import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { TaskCounts, TaskDetail } from "../api/client";
import {
  FakeEventSource,
  json,
  lease,
  project,
  renderWithProviders,
  routeFetch,
  session,
  task,
} from "../test/fakes";
import { counts } from "../test/taskFakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const inMinutes = (minutes: number) => new Date(Date.now() + minutes * 60_000 + 500).toISOString();

type Routes = Parameters<typeof routeFetch>[0];

/** The pages the board reads, with the board's own routes filled in: `tasks` and the counts the server would send. */
function board(tasks: TaskDetail[], over: Routes = {}, totals?: TaskCounts) {
  const by: Record<string, number> = {};
  for (const t of tasks) by[t.status] = (by[t.status] ?? 0) + 1;
  return routeFetch({
    "GET /api/tasks": () => json(200, tasks),
    // Without counts of its own a test gets the totals of the list it gave.
    "GET /api/tasks/counts": () => json(200, totals ?? counts(by)),
    "GET /api/sessions": () => json(200, []),
    "GET /api/projects": () => json(200, []),
    "GET /api/machines": () => json(200, []),
    ...over,
  });
}

describe("the lanes", () => {
  test("each task lands in the lane of its status", async () => {
    board([
      task({ task_id: "q", title: "Queued one" }),
      task({ task_id: "a", title: "Just assigned", status: "assigned", assignment: lease({ task_id: "a" }) }),
      task({ task_id: "b", title: "Stuck", status: "blocked", assignment: lease({ task_id: "b" }) }),
      task({ task_id: "w", title: "Running", status: "in_progress", assignment: lease({ task_id: "w" }) }),
      task({ task_id: "r", title: "Waiting for review", status: "review" }),
      task({ task_id: "d", title: "Finished", status: "done" }),
      task({ task_id: "f", title: "Broke", status: "failed" }),
      task({ task_id: "c", title: "Dropped", status: "cancelled" }),
    ]);
    renderWithProviders("/tasks");

    const queued = await screen.findByRole("region", { name: "Queued" });
    expect(within(queued).getByRole("article", { name: "Queued one" })).toBeInTheDocument();
    expect(queued).toHaveTextContent("Waiting for a session");

    const active = screen.getByRole("region", { name: "Active" });
    expect(within(active).getAllByRole("article").map((card) => card.getAttribute("aria-label"))).toEqual(["Just assigned", "Stuck", "Running"]);
    expect(active).toHaveTextContent("One session each · 1 blocked");

    expect(within(screen.getByRole("region", { name: "Review" })).getByRole("article", { name: "Waiting for review" })).toBeInTheDocument();
    const closed = screen.getByRole("region", { name: "Closed" });
    for (const title of ["Finished", "Broke", "Dropped"]) {
      expect(within(closed).getByRole("article", { name: title })).toBeInTheDocument();
    }
  });

  test("a lane shows the server's true total even when the list holds fewer cards", async () => {
    board([task({ task_id: "d1", status: "done", title: "Closed 1" })], {}, counts({ queued: 1, done: 4_821 }));
    renderWithProviders("/tasks");

    const closed = await screen.findByRole("region", { name: "Closed" });
    expect(closed).toHaveTextContent("4,821 tasks");
    expect(within(closed).getAllByRole("article")).toHaveLength(1);
  });

  test("a held task shows its lease, its session apart from the task status, and its tools", async () => {
    board(
      [
        task({
          task_id: "w",
          title: "Being worked on",
          status: "blocked",
          project_id: "p1",
          priority: 2,
          attempts: 1,
          result_excerpt: "pytest: 3 failed, 212 passed",
          permitted_tools: ["Bash", "Edit"],
          spec_complexity: "L",
          assignment: lease({ task_id: "w", session_id: "4f1c9d2a0b7a2", machine: "mac-mini", lease_expires_at: inMinutes(13), brief_pending: false }),
        }),
      ],
      {
        "GET /api/sessions": () => json(200, [session({ session_id: "4f1c9d2a0b7a2", status: "waiting" })]),
        "GET /api/projects": () => json(200, [project({ project_id: "p1", slug: "billing-api" })]),
      },
    );
    renderWithProviders("/tasks");

    const card = await screen.findByRole("article", { name: "Being worked on" });
    // Two separate signals: the task is blocked while its session is waiting.
    expect(within(card).getByText("blocked")).toBeInTheDocument();
    expect(await within(card).findByText("waiting")).toBeInTheDocument();
    expect(within(card).getByText("billing-api")).toBeInTheDocument();
    expect(within(card).getByText("spec · L")).toBeInTheDocument();
    expect(within(card).getByText("P2")).toBeInTheDocument();
    expect(within(card).getByText("attempt 1/3")).toBeInTheDocument();
    // Why it is blocked, as text.
    expect(within(card).getByText("pytest: 3 failed, 212 passed")).toBeInTheDocument();

    const box = within(card).getByRole("group", { name: "Lease" });
    expect(box).toHaveTextContent(/ends in 1[23]:\d\d if quiet/);
    expect(within(box).getByText("4f1c…a2")).toBeInTheDocument();
    expect(within(box).getByText("mac-mini")).toBeInTheDocument();
    expect(within(card).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Bash", "Edit"]);
    // Held work is not offered for assigning.
    expect(within(card).queryByRole("button", { name: /Assign/ })).not.toBeInTheDocument();
  });

  test("a brief that has not reached the session says so, with the right moment", async () => {
    board([task({ status: "assigned", assignment: lease({ brief_pending: true, lease_expires_at: inMinutes(3) }) })]);
    renderWithProviders("/tasks");

    const card = await screen.findByRole("article");
    expect(card).toHaveTextContent("Brief not delivered yet: it reaches the session when its current turn ends.");
    // The session is not on the sessions list: say so instead of inventing a status.
    expect(within(card).getByText("unknown")).toBeInTheDocument();
    expect(within(card).getByRole("group", { name: "Lease" })).toHaveTextContent(/ends in [23]:\d\d if quiet/);
  });

  test("a brief for an idle session comes with its next prompt", async () => {
    board([task({ status: "assigned", assignment: lease({ session_id: "s1", brief_pending: true, lease_expires_at: inMinutes(3) }) })], {
      "GET /api/sessions": () => json(200, [session({ session_id: "s1", status: "idle" })]),
    });
    renderWithProviders("/tasks");
    expect(await screen.findByText("Brief not delivered yet: it reaches the session with its next prompt.")).toBeInTheDocument();
  });

  test("a queued card names what it waits for and says when a spec is missing", async () => {
    board([
      task({ task_id: "plan", title: "Terraform plan for staging", status: "in_progress", assignment: lease({ task_id: "plan" }) }),
      task({ task_id: "bump", title: "Bump the Postgres image", depends_on: ["plan"], waiting_for: [{ task_id: "plan", title: "Terraform plan for staging", status: "in_progress" }] }),
      task({ task_id: "after-done", title: "Follow up", depends_on: ["old"] }),
      task({ task_id: "old", title: "Old one", status: "done" }),
    ]);
    renderWithProviders("/tasks");

    const waiting = await screen.findByRole("article", { name: "Bump the Postgres image" });
    expect(waiting).toHaveTextContent("Waits for plan · Terraform plan for staging");
    expect(within(waiting).getByRole("link", { name: "plan" })).toHaveAttribute("href", "/tasks/plan");
    expect(within(waiting).getByText("no spec yet")).toBeInTheDocument();
    // It would be refused: the button is off and says why.
    const off = within(waiting).getByRole("button", { name: "Assign Bump the Postgres image" });
    expect(off).toHaveAttribute("aria-disabled", "true");
    expect(off).toHaveAccessibleDescription("Waits for plan");
    const free = screen.getByRole("article", { name: "Follow up" });
    expect(free).not.toHaveTextContent("Waits for");
    expect(within(free).getByRole("button", { name: "Assign Follow up" })).not.toHaveAttribute("aria-disabled");
  });

  test("a queued card that waits for several tasks names them all", async () => {
    board([
      task({
        title: "Release",
        waiting_for: [
          { task_id: "a", title: "One", status: "queued" },
          { task_id: "b", title: "Two", status: "blocked" },
        ],
      }),
    ]);
    renderWithProviders("/tasks");
    expect(await screen.findByRole("article", { name: "Release" })).toHaveTextContent("Waits for 2 tasks: a, b");
  });

  test("a review card is judged on the code review page, and opens a safe pull request only", async () => {
    board([
      task({ task_id: "r1", title: "Reviewed code", status: "review", work_branch: "task/r1", pull_id: "p218", pr_number: 218, pr_state: "open", pr_url: "https://github.com/o/r/pull/218" }),
      task({ task_id: "r2", title: "Hostile PR link", status: "review", work_branch: "task/r2", pull_id: "p9", pr_number: 9, pr_state: "open", pr_url: "javascript:alert(1)" }),
      task({ task_id: "r3", title: "No branch", status: "review" }),
      task({ task_id: "r4", title: "Never pushed", status: "review", work_branch: "beacon/r4" }),
    ]);
    renderWithProviders("/tasks");

    const code = await screen.findByRole("article", { name: "Reviewed code" });
    expect(within(code).getByRole("link", { name: "Judge it" })).toHaveAttribute("href", "/pulls/p218");
    expect(within(code).getByRole("link", { name: "Open PR" })).toHaveAttribute("href", "https://github.com/o/r/pull/218");
    expect(within(code).getByText("PR #218 open")).toBeInTheDocument();

    const hostile = screen.getByRole("article", { name: "Hostile PR link" });
    expect(within(hostile).queryByRole("link", { name: "Open PR" })).not.toBeInTheDocument();
    // Nothing to read a diff of: the judging happens on the task's own page.
    expect(within(screen.getByRole("article", { name: "No branch" })).getByRole("link", { name: "Judge it" })).toHaveAttribute("href", "/tasks/r3");
    expect(within(screen.getByRole("article", { name: "Never pushed" })).getByRole("link", { name: "Judge it" })).toHaveAttribute("href", "/tasks/r4");
  });

  test("older closed work is folded behind a toggle that says how it ended, from the server's counts", async () => {
    const closed = ["done", "done", "failed", "done", "cancelled"] as const;
    board(
      closed.map((status, i) => task({ task_id: `c${i}`, status, title: `Closed ${i}` })),
      {},
      counts({ done: 7, failed: 1, cancelled: 2 }),
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    const lane = await screen.findByRole("region", { name: "Closed" });
    expect(within(lane).getAllByRole("article")).toHaveLength(3);
    expect(lane).toHaveTextContent("7 older · 5 done · 2 cancelled");

    const toggle = within(lane).getByRole("button", { name: /Show/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(within(lane).getAllByRole("article")).toHaveLength(5);
    // The list is capped: say that the older ones listed are not all of them.
    expect(lane).toHaveTextContent("The board holds the newest 5 closed tasks.");
    expect(within(lane).getByRole("button", { name: /Hide/ })).toHaveAttribute("aria-expanded", "true");
  });

  test("a task frame on the stream re-reads the board", async () => {
    let tasks = [task({ task_id: "a", title: "First" })];
    routeFetch({
      "GET /api/tasks": () => json(200, tasks),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
    });
    renderWithProviders("/tasks");
    await screen.findByRole("article", { name: "First" });

    tasks = [task({ task_id: "a", title: "First" }), task({ task_id: "b", title: "Second" })];
    FakeEventSource.latest().emit("task", { task_id: "b" });
    expect(await screen.findByRole("article", { name: "Second" })).toBeInTheDocument();
  });
});

describe("the page's states", () => {
  test("loading shows placeholders, never a bare word", async () => {
    routeFetch({ "GET /api/tasks": () => new Promise<Response>(() => undefined), "GET /api/sessions": () => json(200, []), "GET /api/projects": () => json(200, []) });
    renderWithProviders("/tasks");

    const label = await screen.findByText("Loading tasks");
    expect(label.closest("[aria-busy]")).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByRole("button", { name: "New task" })).not.toBeInTheDocument();
  });

  test("an error says what failed and Retry reads the board again", async () => {
    let healthy = false;
    routeFetch({
      "GET /api/tasks": () => (healthy ? json(200, [task({ title: "Back again" })]) : json(500, { detail: "The database did not answer." })),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load tasks");
    healthy = true;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("article", { name: "Back again" })).toBeInTheDocument();
  });

  test("with no tasks the empty state carries the page's one New task button", async () => {
    board([]);
    renderWithProviders("/tasks");

    expect(await screen.findByText("No tasks yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "New task" })).toHaveLength(1);
  });
});

describe("the project filter", () => {
  const projects = [project({ project_id: "p1", slug: "billing-api", name: "Billing" }), project({ project_id: "p2", slug: "field-app", name: "Field" })];
  const tasks = [
    task({ task_id: "a", title: "Billing work", project_id: "p1" }),
    task({ task_id: "b", title: "Field work", project_id: "p2" }),
    task({ task_id: "c", title: "Loose work", project_id: null }),
  ];
  const routes: Routes = { "GET /api/projects": () => json(200, projects) };

  test("the filter is always a Select with true counts, and the choice is in the address", async () => {
    board(tasks, routes, counts({ queued: 40 }, { p1: { queued: 30 }, p2: { queued: 6 }, none: { queued: 4 } }));
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");

    const open = async () => user.click(await screen.findByRole("button", { name: /^Project/ }));
    await open();
    expect(await screen.findByRole("option", { name: /All projects.*40/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /billing-api.*30/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /No project.*4/ })).toBeInTheDocument();

    await user.click(screen.getByRole("option", { name: /field-app/ }));
    expect(router.state.location.search).toBe("?project=field-app");
    expect(screen.getByRole("region", { name: "Queued" })).toHaveTextContent("6 tasks");
    expect(screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"))).toEqual(["Field work"]);

    await open();
    await user.click(await screen.findByRole("option", { name: /All projects/ }));
    expect(router.state.location.search).toBe("");
    expect(screen.getAllByRole("article")).toHaveLength(3);
  });

  test("a project in the address is applied on load; an unknown one is ignored", async () => {
    board(tasks, routes, counts({ queued: 3 }, { p1: { queued: 1 }, p2: { queued: 1 }, none: { queued: 1 } }));
    renderWithProviders("/tasks?project=_none");
    expect(await screen.findByRole("article", { name: "Loose work" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(1);
  });

  test("an unknown project in the address shows everything", async () => {
    board(tasks, routes);
    renderWithProviders("/tasks?project=nowhere");
    expect(await screen.findByRole("article", { name: "Billing work" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(3);
  });

  test("even a few projects are a Select, so the control never changes form as the list grows", async () => {
    const many = Array.from({ length: 2 }, (_, i) => project({ project_id: `p${i}`, slug: `proj-${i}`, name: `Project ${i}` }));
    board(
      many.map((p) => task({ task_id: `t-${p.project_id}`, project_id: p.project_id })),
      { "GET /api/projects": () => json(200, many) },
      counts({ queued: 5 }, Object.fromEntries(many.map((p) => [p.project_id, { queued: 1 }]))),
    );
    renderWithProviders("/tasks");

    expect(await screen.findByRole("button", { name: /Project/ })).toHaveAttribute("aria-haspopup", "listbox");
    expect(screen.queryByRole("radiogroup", { name: "Project" })).not.toBeInTheDocument();
  });
});

describe("assigning from a card", () => {
  const sessions = [
    session({ session_id: "s-free", machine: "mac-mini", project: "billing-api", project_id: "p1", status: "working" }),
    session({ session_id: "s-busy", machine: "mac-mini", project: "billing-api", project_id: "p1", status: "idle" }),
    session({ session_id: "s-elsewhere", machine: "other-box", project: "billing-api", project_id: "p1" }),
    session({ session_id: "s-stale", machine: "mac-mini", project_id: "p1", stale: true }),
  ];
  const queued = task({ task_id: "q", title: "Write the guide", machine: "mac-mini", project_id: "p1" });
  const holder = task({
    task_id: "h",
    title: "Holds a session",
    status: "in_progress",
    assignment: lease({ task_id: "h", session_id: "s-busy" }),
  });

  test("lists the open sessions that match (a quiet one marked), shows the busy one as unavailable and assigns the chosen one", async () => {
    let list = [queued, holder];
    const posts: unknown[] = [];
    board(list, {
      "GET /api/tasks": () => json(200, list),
      "GET /api/sessions": () => json(200, sessions),
      "POST /api/tasks/q/assign": (init) => {
        posts.push(JSON.parse(String(init?.body)));
        list = [{ ...queued, status: "assigned", assignment: lease({ task_id: "q", session_id: "s-free" }) }, holder];
        return json(200, list[0]);
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(await screen.findByRole("button", { name: "Assign Write the guide" }));
    const dialog = await screen.findByRole("dialog", { name: "Assign “Write the guide”" });
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(3);
    expect(dialog).not.toHaveTextContent("other-box");
    // A stale session is offered too: the operator may hand work to a quiet session that is still open.
    expect(within(dialog).getByText("quiet for a while: the brief reaches it when it next reports")).toBeInTheDocument();
    expect(within(dialog).getByText("holds “Holds a session”")).toBeInTheDocument();
    // A session that holds a task cannot take another: the button says no without a click through.
    const busy = within(dialog).getByRole("button", { name: /Assign to mac-mini s-busy/ });
    expect(busy).toHaveAttribute("aria-disabled", "true");
    await user.click(busy);
    expect(posts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: /Assign to mac-mini s-free/ }));
    await waitFor(() => expect(posts).toEqual([{ session_id: "s-free" }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // The card moved to Active, so its button is gone: the focus lands on the lane it was in, not on the page's top.
    await waitFor(() => expect(screen.getByRole("region", { name: "Queued" })).toHaveFocus());
    expect(within(screen.getByRole("region", { name: "Active" })).getByRole("article", { name: "Write the guide" })).toBeInTheDocument();
  });

  test("a refusal is shown in the dialog, which stays open", async () => {
    board([queued], {
      "GET /api/sessions": () => json(200, [sessions[0]]),
      "POST /api/tasks/q/assign": () => json(409, { detail: "That session holds a task already." }),
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(await screen.findByRole("button", { name: "Assign Write the guide" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: /Assign to/ }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("That session holds a task already.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  test("a dialog with no matching session says what to do", async () => {
    board([queued]);
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    await user.click(await screen.findByRole("button", { name: "Assign Write the guide" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("No open session matches this task’s machine and project. Start a new one below, or edit the task.");
  });

  test("the dialog is a sheet on a phone and returns the focus to the button when closed", async () => {
    stubViewport(true);
    board([queued], { "GET /api/sessions": () => json(200, [sessions[0]]) });
    const user = userEvent.setup();
    renderWithProviders("/tasks?lane=queued");

    const button = await screen.findByRole("button", { name: "Assign Write the guide" });
    await user.click(button);
    const sheet = await screen.findByRole("dialog");
    await user.click(within(sheet).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(button).toHaveFocus());
  });
});

describe("the sort and the date range", () => {
  const projects = [project({ project_id: "p1", slug: "billing-api" }), project({ project_id: "p2", slug: "field-app" })];
  const tasks = [
    task({ task_id: "n", title: "Newest", priority: 0, project_id: "p2" }),
    task({ task_id: "u", title: "Urgent", priority: 3, project_id: null }),
    task({ task_id: "o", title: "Oldest", priority: 1, project_id: "p1" }),
  ];
  const routes: Routes = { "GET /api/projects": () => json(200, projects) };
  const titles = () => screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"));
  /** The board, answering any date window with the same tasks. */
  function windowed() {
    const plain = board(tasks, routes);
    vi.stubGlobal("fetch", (input: string, init?: RequestInit) => {
      if (input.startsWith("/api/tasks/counts?")) return Promise.resolve(json(200, counts({ queued: 3 })));
      if (input.startsWith("/api/tasks?")) return Promise.resolve(json(200, tasks));
      return plain(input, init);
    });
  }

  test("cards stay in the server's order (newest first); Priority and Project are in the address", async () => {
    board(tasks, routes);
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");
    await screen.findByRole("article", { name: "Newest" });
    expect(titles()).toEqual(["Newest", "Urgent", "Oldest"]);

    await user.click(screen.getByRole("button", { name: /^Sort/ }));
    await user.click(await screen.findByRole("option", { name: "Priority" }));
    expect(router.state.location.search).toBe("?sort=priority");
    expect(titles()).toEqual(["Urgent", "Oldest", "Newest"]);

    await user.click(screen.getByRole("button", { name: /^Sort/ }));
    await user.click(await screen.findByRole("option", { name: "Project" }));
    expect(router.state.location.search).toBe("?sort=project");
    expect(titles()).toEqual(["Oldest", "Newest", "Urgent"]);

    await user.click(screen.getByRole("button", { name: /^Sort/ }));
    await user.click(await screen.findByRole("option", { name: "Created" }));
    expect(router.state.location.search).toBe("");
  });

  test("a sort from the address is applied; an unknown one is the default", async () => {
    board(tasks, routes);
    renderWithProviders("/tasks?sort=priority");
    await screen.findByRole("article", { name: "Newest" });
    expect(titles()).toEqual(["Urgent", "Oldest", "Newest"]);
  });

  test("blocked work leads Active only when sorted by priority", async () => {
    const active = [
      task({ task_id: "w", title: "Running", status: "in_progress", assignment: lease({ task_id: "w" }) }),
      task({ task_id: "b", title: "Stuck", status: "blocked", assignment: lease({ task_id: "b" }) }),
    ];
    board(active);
    renderWithProviders("/tasks?sort=priority");
    await screen.findByRole("article", { name: "Stuck" });
    expect(titles()).toEqual(["Stuck", "Running"]);
  });

  test("a date range asks the server for local day bounds, for the list and the counts", async () => {
    const asked: string[] = [];
    const record = (url: string, body: unknown) => () => (asked.push(url), json(200, body));
    // Local midnights: the first day, and the day after the last.
    const query = new URLSearchParams({
      created_from: new Date(2026, 10, 1).toISOString(),
      created_to: new Date(2026, 10, 3).toISOString(),
    }).toString();
    routeFetch({
      [`GET /api/tasks?${query}`]: record("tasks", [tasks[0]]),
      [`GET /api/tasks/counts?${query}`]: record("counts", counts({ queued: 1 })),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
      "GET /api/machines": () => json(200, []),
    });
    renderWithProviders("/tasks?from=2026-11-01&to=2026-11-02");
    expect(await screen.findByRole("article", { name: "Newest" })).toBeInTheDocument();
    expect(asked.sort()).toEqual(["counts", "tasks"]);
    expect(screen.getByLabelText("From")).toHaveValue("2026-11-01");
    expect(screen.getByLabelText("To")).toHaveValue("2026-11-02");
  });

  test("a preset writes from= and Any time clears it", async () => {
    windowed();
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");
    await screen.findByRole("article", { name: "Newest" });

    await user.click(screen.getByRole("button", { name: /^Created/ }));
    await user.click(await screen.findByRole("option", { name: "Last 7 days" }));
    expect(router.state.location.search).toMatch(/^\?from=\d{4}-\d{2}-\d{2}$/);

    await user.click(screen.getByRole("button", { name: /^Created/ }));
    await user.click(await screen.findByRole("option", { name: "Any time" }));
    expect(router.state.location.search).toBe("");
  });

  test("Custom range shows two date inputs that write from and to", async () => {
    windowed();
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");
    await screen.findByRole("article", { name: "Newest" });

    await user.click(screen.getByRole("button", { name: /^Created/ }));
    await user.click(await screen.findByRole("option", { name: "Custom range" }));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-11-01" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-11-05" } });
    expect(router.state.location.search).toBe("?from=2026-11-01&to=2026-11-05");
  });

  test("a range that matches nothing keeps the filters on screen", async () => {
    const query = new URLSearchParams({ created_from: new Date(2025, 0, 1).toISOString() }).toString();
    routeFetch({
      [`GET /api/tasks?${query}`]: () => json(200, []),
      [`GET /api/tasks/counts?${query}`]: () => json(200, counts({})),
      "GET /api/sessions": () => json(200, []),
      "GET /api/projects": () => json(200, []),
      "GET /api/machines": () => json(200, []),
    });
    renderWithProviders("/tasks?from=2025-01-01");
    expect(await screen.findByRole("button", { name: /^Created/ })).toBeInTheDocument();
    expect(screen.queryByText("No tasks yet")).not.toBeInTheDocument();
  });
});

describe("the phone", () => {
  beforeEach(() => stubViewport(true));
  const tasks = [
    task({ task_id: "q", title: "Queued one" }),
    task({ task_id: "b", title: "Stuck on a test", status: "blocked", assignment: lease({ task_id: "b" }) }),
    task({ task_id: "w", title: "Running", status: "in_progress", assignment: lease({ task_id: "w" }) }),
    task({ task_id: "r", title: "Ready to judge", status: "review" }),
  ];

  test("opens on Review while a task waits for you, with a teaser to Active", async () => {
    board(tasks);
    const user = userEvent.setup();
    const { router } = renderWithProviders("/tasks");

    const lanes = await screen.findByRole("radiogroup", { name: "Lane" });
    expect(within(lanes).getByRole("radio", { name: /Review/ })).toBeChecked();
    expect(screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"))).toEqual(["Ready to judge"]);

    const teaser = screen.getByRole("button", { name: /Active · 2/ });
    expect(teaser).toHaveTextContent("1 blocked: Stuck on a test");
    await user.click(teaser);
    expect(router.state.location.search).toBe("?lane=active");
    expect(screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"))).toEqual(["Stuck on a test", "Running"]);
    // From Active the teaser points back at Review.
    expect(screen.getByRole("button", { name: /Review · 1/ })).toHaveTextContent("Ready to judge");
  });

  test("opens on Active when nothing waits for review, and the lane tabs carry the counts", async () => {
    board(tasks.filter((t) => t.status !== "review"));
    const user = userEvent.setup();
    renderWithProviders("/tasks");

    const lanes = await screen.findByRole("radiogroup", { name: "Lane" });
    expect(within(lanes).getByRole("radio", { name: /Active/ })).toBeChecked();
    expect(within(lanes).getByRole("radio", { name: /Queued.*1/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Review ·/ })).not.toBeInTheDocument();

    await user.click(within(lanes).getByRole("radio", { name: /Queued/ }));
    expect(screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"))).toEqual(["Queued one"]);
  });

  test("Sort and Created live in a Filters sheet", async () => {
    board(tasks);
    const user = userEvent.setup();
    renderWithProviders("/tasks");
    await screen.findByRole("radiogroup", { name: "Lane" });
    expect(screen.queryByRole("button", { name: /^Sort/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Filters" }));
    expect(await screen.findByRole("button", { name: /^Sort/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Created/ })).toBeInTheDocument();
  });

  test("the lane in the address is honoured", async () => {
    board(tasks);
    renderWithProviders("/tasks?lane=queued");
    expect(await screen.findByRole("article", { name: "Queued one" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(1);
  });
});
