import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import { aiStatus, FakeEventSource, json, machine, project, renderWithProviders, routeFetch, task } from "../test/fakes";
import { openSpec, spec } from "../test/taskFakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

type Routes = Parameters<typeof routeFetch>[0];

const billing = project({ project_id: "p1", slug: "billing-api", name: "Billing", repos: ["northwind/billing-api"] });
const monorepo = project({ project_id: "p2", slug: "mono", name: "Mono", repos: ["northwind/web", "northwind/api"] });

function setup(over: Routes = {}) {
  return routeFetch({
    "GET /api/tasks": () => json(200, []),
    "GET /api/tasks/counts": () => json(200, { by_status: {}, by_project: [] }),
    "GET /api/sessions": () => json(200, []),
    "GET /api/projects": () => json(200, [billing, monorepo]),
    "GET /api/machines": () => json(200, [machine({ name: "studio" })]),
    "GET /api/ai/status": () => json(200, aiStatus({ models: ["orchestrator", "reviewer"] })),
    ...over,
  });
}

/** What the page sent to `POST /api/tasks`. */
function creating(sent: unknown[]): Routes {
  return {
    "POST /api/tasks": (init) => {
      sent.push(JSON.parse(String(init?.body)));
      return json(201, task({ task_id: "new1", title: "Created" }));
    },
    "GET /api/tasks/new1": () => json(200, task({ task_id: "new1", title: "Created" })),
    "GET /api/tasks/new1/assignments": () => json(200, []),
  };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  renderWithProviders("/tasks");
  await user.click(await screen.findByRole("button", { name: "New task" }));
  return await screen.findByRole("dialog", { name: "New task" });
}

async function write(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, title = "Add retry headers", brief = "Store the header.") {
  await user.type(within(dialog).getByRole("textbox", { name: "Title" }), title);
  await user.click(within(dialog).getByRole("textbox", { name: "Brief" }));
  await user.paste(brief);
}

async function choose(user: ReturnType<typeof userEvent.setup>, label: RegExp, option: RegExp) {
  await user.click(screen.getByRole("button", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
}

describe("creating a task", () => {
  test("sends what was written, with the defaults of the form, and goes to the new task", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);

    // Nothing to send until there is a title and a brief.
    const create = within(dialog).getByRole("button", { name: "Create task" });
    expect(create).toBeDisabled();
    await write(user, dialog);
    await user.click(within(dialog).getByRole("textbox", { name: "Acceptance criteria" }));
    await user.paste("- [ ] Both fields show");
    await user.click(create);

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      title: "Add retry headers",
      brief: "Store the header.",
      acceptance: "- [ ] Both fields show",
      project_id: null,
      machine: null,
      priority: 0,
      max_attempts: 3,
      depends_on: [],
      permitted_tools: null,
      spec_id: null,
    });
    expect(await screen.findByRole("heading", { level: 1, name: "Created" })).toBeInTheDocument();
  });

  test("priority P2, a machine, max attempts and permitted tools are sent as chosen", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);

    await user.click(within(dialog).getByRole("radio", { name: "P2" }));
    expect(within(dialog).getByText("P2 · high: picked before P0 and P1, after P3")).toBeInTheDocument();
    await choose(user, /^Machine/, /studio/);
    await user.click(within(dialog).getByRole("button", { name: "Increase Max attempts" }));
    await user.click(within(dialog).getByRole("button", { name: "Add tool" }));
    // Enter adds the tool; it must not also create the task.
    await user.type(within(dialog).getByRole("textbox", { name: "Tool name" }), "Bash{Enter}");
    expect(sent).toEqual([]);
    expect(within(dialog).getByRole("button", { name: "Remove Bash" })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ priority: 2, machine: "studio", max_attempts: 4, permitted_tools: ["Bash"] });
  });

  test("several tasks to wait for are chosen at once and one is taken back", async () => {
    const sent: unknown[] = [];
    setup({
      ...creating(sent),
      "GET /api/tasks": () => json(200, [task({ task_id: "a", title: "Plan" }), task({ task_id: "b", title: "Build" })]),
      "GET /api/tasks/counts": () =>
        json(200, {
          by_status: { queued: 2, assigned: 0, in_progress: 0, blocked: 0, review: 0, done: 0, failed: 0, cancelled: 0 },
          by_project: [],
        }),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);

    await user.click(within(dialog).getByRole("button", { name: "Add task" }));
    const picker = await screen.findByRole("dialog", { name: "This task waits for" });
    await user.click(within(picker).getByRole("checkbox", { name: /Plan/ }));
    await user.click(within(picker).getByRole("checkbox", { name: /Build/ }));
    await user.click(within(picker).getByRole("button", { name: "Done" }));
    await user.click(await within(dialog).findByRole("button", { name: "Do not wait for Plan" }));
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ depends_on: ["b"] });
  });

  test("a pattern or allow-everything is refused as a tool before anything is sent", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);

    await user.click(within(dialog).getByRole("button", { name: "Add tool" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Tool name" }), "Bash(pytest*){Enter}");
    expect(within(dialog).getByRole("alert")).toHaveTextContent("not a tool name");
    expect(within(dialog).queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument();
    await user.clear(within(dialog).getByRole("textbox", { name: "Tool name" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Tool name" }), "*{Enter}");
    expect(within(dialog).getByRole("alert")).toHaveTextContent("is not a tool");
  });

  test("a project with several repositories asks which, and the base branch goes with it", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);

    await choose(user, /^Project/, /mono/);
    await choose(user, /^Repository/, /northwind\/api/);
    await user.clear(within(dialog).getByRole("textbox", { name: "Base branch" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Base branch" }), "develop");
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ project_id: "p2", repo: "northwind/api", base_branch: "develop" });
  });

  test("a project with one repository says so, and what is not chosen is left to the server", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);

    await choose(user, /^Project/, /billing-api/);
    expect(within(dialog).getByText("billing-api has one repository.")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ project_id: "p1", repo: null, base_branch: null });
  });

  test("a task without a project has no branch fields", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);
    expect(within(dialog).queryByRole("textbox", { name: "Base branch" })).not.toBeInTheDocument();
  });

  test("a refusal by the server is shown and the window stays open", async () => {
    setup({ "POST /api/tasks": () => json(409, { detail: "that project is archived", code: "project_archived" }) });
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("that project is archived");
    expect(screen.getByRole("dialog", { name: "New task" })).toBeInTheDocument();
  });

  test("Ctrl+Enter creates from inside the brief", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);
    fireEvent.keyDown(within(dialog).getByRole("textbox", { name: "Brief" }), { key: "Enter", ctrlKey: true });

    await waitFor(() => expect(sent).toHaveLength(1));
  });
});

describe("cancelling", () => {
  test("a form nobody wrote in closes at once, and the focus returns to New task", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog", { name: "New task" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New task" })).toHaveFocus();
  });

  test("a form with something in it asks before it is thrown away", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);

    await user.keyboard("{Escape}");
    const sheet = await screen.findByRole("dialog", { name: "Discard your changes?" });
    await user.click(within(sheet).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("dialog", { name: "New task" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Title" })).toHaveValue("Add retry headers");

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Discard your changes?" })).getByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});

describe("the execution spec of a new task", () => {
  test("says what it needs before it can be asked for, and Generate is unavailable meanwhile", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);

    const generate = within(dialog).getByRole("button", { name: "Generate spec" });
    expect(generate).toHaveAttribute("aria-disabled", "true");
    expect(within(dialog).getByText("Choose a project, then write a title and a brief: the model reads them.")).toBeInTheDocument();
    await choose(user, /^Project/, /billing-api/);
    expect(within(dialog).getByText("Write a title and a brief first: the model reads them.")).toBeInTheDocument();
    await write(user, dialog);
    expect(generate).not.toHaveAttribute("aria-disabled", "true");
  });

  test("asks for a spec with the chosen model, shows it while it is written and when it is ready", async () => {
    const asked: unknown[] = [];
    let draft = openSpec("queued", { spec_id: "sp-draft", task_id: null });
    setup({
      "POST /api/task-specs": (init) => {
        asked.push(JSON.parse(String(init?.body)));
        return json(202, draft);
      },
      "GET /api/task-specs/sp-draft": () => json(200, draft),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);
    await choose(user, /^Model/, /reviewer/);
    await user.click(within(dialog).getByRole("button", { name: "Generate spec" }));

    expect(asked).toEqual([{ project_id: "p1", title: "Add retry headers", brief: "Store the header.", acceptance: null, model: "reviewer" }]);
    expect(await within(dialog).findByText("queued")).toBeInTheDocument();
    expect(within(dialog).getByText(/Waiting for the worker/)).toBeInTheDocument();

    // The stream says the draft changed: the page reads it again.
    draft = openSpec("running", { spec_id: "sp-draft", task_id: null });
    FakeEventSource.latest().emit("task_spec", { spec_id: "sp-draft", status: "running" });
    expect(await within(dialog).findByText("generating")).toBeInTheDocument();

    draft = spec({ spec_id: "sp-draft", task_id: null, is_current: false, complexity: "L", complexity_reason: "A migration." });
    FakeEventSource.latest().emit("task_spec", { spec_id: "sp-draft", status: "done" });
    expect(await within(dialog).findByText("generated")).toBeInTheDocument();
    expect(within(dialog).getByText("A migration.")).toBeInTheDocument();
    expect(within(dialog).getByRole("heading", { name: "Approach" })).toBeInTheDocument();
  });

  test("a failed draft says why and can be asked for again", async () => {
    let calls = 0;
    setup({
      "POST /api/task-specs": () => {
        calls += 1;
        return json(202, openSpec("queued", { spec_id: "sp-draft", task_id: null }));
      },
      "GET /api/task-specs/sp-draft": () => json(200, openSpec("running", { status: "failed", state: "failed", spec_id: "sp-draft", task_id: null, error: "the model call failed: the model endpoint did not answer in time" })),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Generate spec" }));

    expect(await within(dialog).findByText("the model call failed: the model endpoint did not answer in time")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Generate again" }));
    expect(calls).toBe(2);
  });

  test("a spec written before the brief changed says it is out of date", async () => {
    setup({
      "POST /api/task-specs": () => json(202, spec({ spec_id: "sp-draft", task_id: null })),
      "GET /api/task-specs/sp-draft": () => json(200, spec({ spec_id: "sp-draft", task_id: null })),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Generate spec" }));
    await within(dialog).findByText("generated");
    expect(within(dialog).queryByText(/changed since this spec was written/)).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("textbox", { name: "Brief" }));
    await user.paste(" And log it.");
    expect(within(dialog).getByText(/changed since this spec was written/)).toBeInTheDocument();
  });

  test("a finished draft goes with the task, and a refusal drops it so the task can still be made", async () => {
    const sent: Record<string, unknown>[] = [];
    let refuse = true;
    setup({
      "POST /api/task-specs": () => json(202, spec({ spec_id: "sp-draft", task_id: null })),
      "GET /api/task-specs/sp-draft": () => json(200, spec({ spec_id: "sp-draft", task_id: null })),
      "POST /api/tasks": (init) => {
        sent.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        if (refuse) return json(409, { detail: "the spec is older than 7 days", code: "spec_not_attachable" });
        return json(201, task({ task_id: "new1", title: "Created" }));
      },
      "GET /api/tasks/new1": () => json(200, task({ task_id: "new1", title: "Created" })),
      "GET /api/tasks/new1/assignments": () => json(200, []),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Generate spec" }));
    await within(dialog).findByText("generated");
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].spec_id).toBe("sp-draft");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("the spec is older than 7 days");
    expect(within(dialog).queryByText("generated")).not.toBeInTheDocument();

    refuse = false;
    await user.click(within(dialog).getByRole("button", { name: "Create task" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1].spec_id).toBeNull();
  });

  test("with AI off the refusal is shown in words and nothing is generated", async () => {
    setup({
      "GET /api/ai/status": () => json(200, aiStatus({ configured: true })),
      "POST /api/task-specs": () => json(409, { detail: "AI is off", code: "ai_off" }),
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Generate spec" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("AI is off, so no spec can be written.");
  });

  test("when AI is not configured the button is unavailable and says why", async () => {
    setup({ "GET /api/ai/status": () => json(200, aiStatus({ configured: false, reachable: null, models: [] })) });
    const user = userEvent.setup();
    const dialog = await open(user);
    await choose(user, /^Project/, /billing-api/);
    await write(user, dialog);

    expect(await within(dialog).findByText("AI is off, so no spec can be written.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Generate spec" })).toHaveAttribute("aria-disabled", "true");
  });
});

describe("editing a task", () => {
  const queued = task({
    task_id: "e1",
    title: "Round totals",
    brief: "Round each line.",
    acceptance: "- [ ] A test",
    priority: 7,
    status: "queued",
    project_id: "p1",
    repo: "northwind/billing-api",
    base_branch: "main",
  });

  function edit(over: Routes = {}) {
    return setup({
      "GET /api/tasks/e1": () => json(200, queued),
      "GET /api/tasks/e1/assignments": () => json(200, []),
      ...over,
    });
  }

  test("starts from the task, and a priority the panel cannot draw is left alone unless it is changed", async () => {
    const patches: unknown[] = [];
    edit({
      "PATCH /api/tasks/e1": (init) => {
        patches.push(JSON.parse(String(init?.body)));
        return json(200, queued);
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/e1");
    await user.click(await screen.findByRole("button", { name: "Edit" }));

    const dialog = await screen.findByRole("dialog", { name: "Edit task" });
    expect(within(dialog).getByRole("textbox", { name: "Title" })).toHaveValue("Round totals");
    expect(within(dialog).getByRole("textbox", { name: "Brief" })).toHaveValue("Round each line.");
    // 7 is drawn as P3 but nothing is sent for it until the person chooses a level.
    expect(within(dialog).getByRole("radio", { name: "P3" })).toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).not.toHaveProperty("priority");
    expect(patches[0]).toMatchObject({ title: "Round totals", base_branch: "main" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit task" })).not.toBeInTheDocument());
  });

  test("choosing a level sends it, and a held task has no branch fields to change", async () => {
    const patches: unknown[] = [];
    edit({
      "GET /api/tasks/e1": () => json(200, { ...queued, status: "in_progress", assignment: null }),
      "PATCH /api/tasks/e1": (init) => {
        patches.push(JSON.parse(String(init?.body)));
        return json(200, queued);
      },
    });
    const user = userEvent.setup();
    renderWithProviders("/tasks/e1");
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit task" });

    expect(within(dialog).queryByRole("textbox", { name: "Base branch" })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("radio", { name: "P1" }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({ priority: 1 });
    expect(patches[0]).not.toHaveProperty("base_branch");
  });
});

describe("keyboard", () => {
  test("Enter in the title does not create a task that is not complete, nor twice", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);

    await user.type(within(dialog).getByRole("textbox", { name: "Title" }), "Only a title{Enter}");
    expect(sent).toEqual([]);
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("textbox", { name: "Brief" }));
    await user.paste("Now a brief.");
    await user.click(within(dialog).getByRole("textbox", { name: "Title" }));
    await user.keyboard("{Enter}{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
  });

  test("Ctrl+Enter in the tool name field creates the task; plain Enter only adds the tool", async () => {
    const sent: unknown[] = [];
    setup(creating(sent));
    const user = userEvent.setup();
    const dialog = await open(user);
    await write(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Add tool" }));
    const field = within(dialog).getByRole("textbox", { name: "Tool name" });
    await user.type(field, "Bash");
    fireEvent.keyDown(field, { key: "Enter", ctrlKey: true });

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ permitted_tools: null });
  });

  test("Generate spec is never the yellow button: the window already has its one", async () => {
    setup();
    const user = userEvent.setup();
    const dialog = await open(user);
    expect(within(dialog).getByRole("button", { name: "Generate spec" })).toHaveAttribute("data-variant", "secondary");
    expect(within(dialog).getByRole("button", { name: "Create task" })).toHaveAttribute("data-variant", "primary");
  });
});
