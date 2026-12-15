import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { TaskDetail } from "../api/client";
import { aiStatus, FakeEventSource, json, lease, project, renderWithProviders, routeFetch, session, task } from "../test/fakes";
import { openSpec, spec } from "../test/taskFakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

type Routes = Parameters<typeof routeFetch>[0];

/** The task page with the task as the server holds it; `current.value` changes between reads. */
function serve(overrides: Partial<TaskDetail> = {}, extra: Routes = {}, ai = aiStatus({ models: ["orchestrator", "reviewer"] })) {
  const current = { value: task({ task_id: "t1", title: "Round totals", project_id: "p1", ...overrides }) };
  routeFetch({
    "GET /api/tasks/t1": () => json(200, current.value),
    "GET /api/tasks/t1/assignments": () => json(200, []),
    "GET /api/tasks": () => json(200, [current.value]),
    "GET /api/sessions": () => json(200, [session({ session_id: "s1" })]),
    "GET /api/sessions/s1/messages": () => json(200, []),
    "GET /api/projects": () => json(200, [project({ project_id: "p1", slug: "billing-api" })]),
    "GET /api/ai/status": () => json(200, ai),
    ...extra,
  });
  return current;
}

async function block() {
  return await screen.findByRole("region", { name: /Execution spec/ });
}

describe("a task with no spec yet", () => {
  test("Generate asks for one with the default model and the task shows it queued until the worker is done", async () => {
    const asked: unknown[] = [];
    const current = serve(
      { spec: null },
      {
        "POST /api/tasks/t1/spec/generate": (init) => {
          asked.push(JSON.parse(String(init?.body)));
          current.value = { ...current.value, spec: openSpec("queued", { task_id: "t1" }), spec_status: "queued" };
          return json(202, current.value.spec);
        },
      },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Generate spec" }));
    await waitFor(() => expect(asked).toEqual([{ model: "orchestrator", replace_edits: false }]));
    const panel = await block();
    expect(await within(panel).findByText("queued")).toBeInTheDocument();
    expect(panel).toHaveTextContent("Waiting for the worker");
    // While one is on its way no second one can be asked for.
    expect(within(panel).queryByRole("button", { name: /Generate|Regenerate/ })).not.toBeInTheDocument();

    // The stream says the task changed: the running generation is shown, then the finished spec.
    current.value = { ...current.value, spec: openSpec("running", { task_id: "t1" }) };
    FakeEventSource.latest().emit("task", { task_id: "t1" });
    expect(await within(panel).findByText("generating")).toBeInTheDocument();

    current.value = { ...current.value, spec: spec({ task_id: "t1" }), spec_complexity: "M", spec_status: "done" };
    FakeEventSource.latest().emit("task", { task_id: "t1" });
    expect(await within(panel).findByText("generated")).toBeInTheDocument();
  });

  test("another model can be chosen first", async () => {
    const asked: unknown[] = [];
    serve({ spec: null }, { "POST /api/tasks/t1/spec/generate": (init) => { asked.push(JSON.parse(String(init?.body))); return json(202, openSpec("queued")); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: /^Model/ }));
    await user.click(await screen.findByRole("option", { name: "reviewer" }));
    await user.click(screen.getByRole("button", { name: "Generate spec" }));
    await waitFor(() => expect(asked).toEqual([{ model: "reviewer", replace_edits: false }]));
  });

  test("with AI off the button is unavailable and says why; a refusal by code says it in words", async () => {
    serve({ spec: null }, {}, aiStatus({ configured: false, reachable: null, models: [] }));
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(await within(panel).findByText("AI is off, so no spec can be written.")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Generate spec" })).toHaveAttribute("aria-disabled", "true");
  });

  test.each([
    ["ai_off", 409, "AI is off (BEACON_AI_BASE_URL is not set)", "AI is off, so no spec can be written."],
    ["unknown_model", 422, "unknown model", "That model is not offered any more."],
    ["spec_rate_limited", 429, "30 specs an hour is the limit; try again in 20 minutes", "30 specs an hour is the limit; try again in 20 minutes"],
    ["spec_generating", 409, "a spec is being generated", "A spec for this task is being written already."],
    ["project_archived", 409, "that project is archived", "The project is archived"],
  ])("the refusal %s is shown as a sentence", async (code, status, detail, shown) => {
    serve({ spec: null }, { "POST /api/tasks/t1/spec/generate": () => json(status, { detail, code }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Generate spec" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(shown);
  });

  test("a finished task that never had a spec has no spec block", async () => {
    serve({ spec: null, status: "done", result: "Done." });
    renderWithProviders("/tasks/t1");
    await screen.findByRole("heading", { level: 1, name: /Round totals/ });
    expect(screen.queryByRole("region", { name: /Execution spec/ })).not.toBeInTheDocument();
  });
});

describe("a generated spec", () => {
  test("shows what the model wrote and what it read, as text", async () => {
    serve({
      spec: spec({
        task_id: "t1",
        approach: ["Round with `ROUND_HALF_EVEN`.", "<script>alert(1)</script> and [a link](javascript:alert(2))"],
        sources: [
          { kind: "brief", ref: "", title: "the brief" },
          { kind: "criteria", ref: "3", title: "acceptance criteria" },
          { kind: "ledger", ref: "#12", title: "Migrations ship a downgrade" },
          { kind: "kb", ref: "p/ADR.md", title: "ADR-003 Webhook retries" },
          { kind: "code", ref: "models/webhook.py", title: "models/webhook.py" },
        ],
        complexity: "L",
        complexity_reason: "A migration on invoices.",
        model_tier: "strong",
        suggested_model: "reviewer",
      }),
    });
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(panel).toHaveTextContent("from the brief, the criteria, 1 ledger entry, 1 KB page and the repository");
    expect(within(panel).getByText("L · large")).toBeInTheDocument();
    expect(within(panel).getByText("A migration on invoices.")).toBeInTheDocument();
    expect(within(panel).getByText("strong · reviewer")).toBeInTheDocument();
    expect(within(panel).getByRole("heading", { name: "Approach" })).toBeInTheDocument();
    expect(within(panel).getByText("ledger #12 · Migrations ship a downgrade")).toBeInTheDocument();
    expect(within(panel).getByText("KB · ADR-003 Webhook retries")).toBeInTheDocument();
    expect(within(panel).getByText("code · models/webhook.py")).toBeInTheDocument();
    // Model text over agent data: no markup, no link.
    expect(panel.querySelector("script")).toBeNull();
    expect(within(panel).queryByRole("link")).not.toBeInTheDocument();
    expect(panel).toHaveTextContent("<script>alert(1)</script>");
  });

  test("says what went to the session: the whole spec, or a pointer to its tool", async () => {
    serve(
      { spec: spec({ task_id: "t1" }), status: "in_progress", assignment: lease({ task_id: "t1", spec_sent: "pointer", delivered_at: "2026-11-21T12:01:00Z", brief_pending: false }) },
    );
    renderWithProviders("/tasks/t1");
    expect(await within(await block()).findByText(/the session got a pointer and reads it with its task_spec tool/i)).toBeInTheDocument();
  });

  test("a spec older than the brief says so and Regenerate is the way out", async () => {
    serve({ spec: spec({ task_id: "t1", stale: true }) });
    renderWithProviders("/tasks/t1");
    expect(await within(await block()).findByText(/The brief or the criteria changed since this spec was written/)).toBeInTheDocument();
  });

  test("Regenerate asks again with the model the spec was written with", async () => {
    const asked: unknown[] = [];
    serve({ spec: spec({ task_id: "t1", model: "reviewer" }) }, { "POST /api/tasks/t1/spec/generate": (init) => { asked.push(JSON.parse(String(init?.body))); return json(202, openSpec("queued")); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Regenerate" }));
    await waitFor(() => expect(asked).toEqual([{ model: "reviewer", replace_edits: false }]));
  });

  test("a regeneration in flight leaves the current spec in place and cannot be asked for twice", async () => {
    serve({ spec: spec({ task_id: "t1" }), spec_regeneration: openSpec("running", { spec_id: "sp2", is_current: false, task_id: "t1" }) });
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(await within(panel).findByText(/A new spec is being written \(generating\)/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Regenerate" })).toHaveAttribute("aria-disabled", "true");
    expect(within(panel).getByRole("heading", { name: "Approach" })).toBeInTheDocument();
  });

  test("a failed regeneration says why and keeps the spec you have", async () => {
    serve({ spec: spec({ task_id: "t1" }), spec_regeneration: openSpec("running", { status: "failed", state: "failed", error: "the model's answer is not JSON", spec_id: "sp2", is_current: false, task_id: "t1" }) });
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(await within(panel).findByText("the model's answer is not JSON")).toBeInTheDocument();
    expect(within(panel).getByRole("heading", { name: "Approach" })).toBeInTheDocument();
    // The failed attempt is over: Regenerate is available again.
    expect(within(panel).getByRole("button", { name: "Regenerate" })).not.toHaveAttribute("aria-disabled", "true");
  });

  test("a failed first generation shows the reason and can be tried again", async () => {
    const asked: unknown[] = [];
    serve(
      { spec: openSpec("running", { status: "failed", state: "failed", error: "the model call failed: the model endpoint did not answer in time", task_id: "t1" }) },
      { "POST /api/tasks/t1/spec/generate": (init) => { asked.push(JSON.parse(String(init?.body))); return json(202, openSpec("queued")); } },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(await within(panel).findByText("the model call failed: the model endpoint did not answer in time")).toBeInTheDocument();
    expect(within(panel).getByText("failed")).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Generate again" }));
    await waitFor(() => expect(asked).toHaveLength(1));
  });
});

describe("a spec you edited", () => {
  const edited = () => spec({ task_id: "t1", state: "edited", edited_at: "2026-11-21T12:05:00Z", edited_by_id: "owner" });

  test("is marked, and Regenerate asks before it replaces your edits", async () => {
    const asked: unknown[] = [];
    serve({ spec: edited() }, { "POST /api/tasks/t1/spec/generate": (init) => { asked.push(JSON.parse(String(init?.body))); return json(202, openSpec("queued")); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    expect(await within(await block()).findByText("edited by you")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    const dialog = await screen.findByRole("dialog", { name: "Replace your edits?" });
    expect(asked).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(asked).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Regenerate" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Replace your edits?" })).getByRole("button", { name: "Replace my edits" }));
    await waitFor(() => expect(asked).toEqual([{ model: "orchestrator", replace_edits: true }]));
  });

  test("an edit made elsewhere is caught by the server: its refusal opens the same question", async () => {
    const asked: Record<string, unknown>[] = [];
    serve(
      { spec: spec({ task_id: "t1" }) },
      {
        "POST /api/tasks/t1/spec/generate": (init) => {
          const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
          asked.push(body);
          return body.replace_edits ? json(202, openSpec("queued")) : json(409, { detail: "the spec holds your edits", code: "spec_edited" });
        },
      },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Regenerate" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This spec holds your edits");
    await user.click(screen.getByRole("button", { name: "Replace my edits" }));
    await waitFor(() => expect(asked.map((a) => a.replace_edits)).toEqual([false, true]));
  });
});

describe("editing the spec", () => {
  test("saves every field, with the lists one entry per line", async () => {
    const puts: unknown[] = [];
    serve(
      { spec: spec({ task_id: "t1", spec_id: "sp9" }) },
      { "PUT /api/task-specs/sp9": (init) => { puts.push(JSON.parse(String(init?.body))); return json(200, spec({ task_id: "t1", spec_id: "sp9", state: "edited" })); } },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Edit spec" }));
    await user.click(screen.getByRole("radio", { name: "XL · extra large" }));
    const approach = screen.getByRole("textbox", { name: "Approach" });
    await user.clear(approach);
    await user.type(approach, "First step{Enter}{Enter}Second step");
    await user.click(screen.getByRole("button", { name: "Save spec" }));

    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toEqual({
      complexity: "XL",
      complexity_reason: "Two modules and a migration.",
      approach: ["First step", "Second step"],
      tests: ["migration round trip"],
      risks: ["The backfill touches every row."],
      open_questions: ["Should credit notes follow the same rule?"],
    });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save spec" })).not.toBeInTheDocument());
  });

  test("too many lines are refused before anything is sent", async () => {
    const puts: unknown[] = [];
    serve({ spec: spec({ task_id: "t1", spec_id: "sp9" }) }, { "PUT /api/task-specs/sp9": (init) => { puts.push(init); return json(200, spec()); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Edit spec" }));
    const risks = screen.getByRole("textbox", { name: "Risks" });
    await user.clear(risks);
    await user.click(risks);
    await user.paste(Array.from({ length: 21 }, (_, i) => `Risk ${i}`).join("\n"));
    await user.click(screen.getByRole("button", { name: "Save spec" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Risks: at most 20 lines");
    expect(puts).toEqual([]);
  });

  test("a spec that stopped being editable says so and the form stays open", async () => {
    serve({ spec: spec({ task_id: "t1", spec_id: "sp9" }) }, { "PUT /api/task-specs/sp9": () => json(409, { detail: "not editable", code: "spec_not_editable" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Edit spec" }));
    await user.click(screen.getByRole("button", { name: "Save spec" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot be edited now");
    expect(screen.getByRole("button", { name: "Save spec" })).toBeInTheDocument();
  });
});

describe("removing the spec", () => {
  test("asks first and removes it with its earlier versions only when confirmed", async () => {
    let removed = 0;
    serve({ spec: spec({ task_id: "t1" }) }, { "DELETE /api/tasks/t1/spec": () => { removed += 1; return json(204, null); } });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    await user.click(await screen.findByRole("button", { name: "Remove spec…" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove the spec?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep it" }));
    expect(removed).toBe(0);

    await user.click(screen.getByRole("button", { name: "Remove spec…" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Remove the spec?" })).getByRole("button", { name: "Remove spec" }));
    await waitFor(() => expect(removed).toBe(1));
  });
});

describe("on a phone", () => {
  beforeEach(() => stubViewport(true));

  test("the spec is one line behind a chevron until it is opened", async () => {
    serve({ spec: spec({ task_id: "t1", complexity: "L" }) });
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");

    const panel = await block();
    expect(within(panel).getByText(/L · large · suggested standard model · 2 steps/)).toBeInTheDocument();
    expect(within(panel).queryByRole("heading", { name: "Approach" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Regenerate" })).not.toBeInTheDocument();

    await user.click(within(panel).getByRole("button", { name: "Expand the spec" }));
    expect(within(panel).getByRole("heading", { name: "Approach" })).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Regenerate" })).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Collapse the spec" }));
    expect(within(panel).queryByRole("heading", { name: "Approach" })).not.toBeInTheDocument();
  });
});

describe("review fixes", () => {
  test("an edit is saved on the spec it was opened on, even if a newer one became current meanwhile", async () => {
    const puts: string[] = [];
    const current = serve(
      { spec: spec({ task_id: "t1", spec_id: "spA" }) },
      { "PUT /api/task-specs/spA": () => { puts.push("spA"); return json(200, spec({ spec_id: "spA" })); }, "PUT /api/task-specs/spB": () => { puts.push("spB"); return json(200, spec({ spec_id: "spB" })); } },
    );
    const user = userEvent.setup();
    renderWithProviders("/tasks/t1");
    await user.click(await screen.findByRole("button", { name: "Edit spec" }));

    current.value = { ...current.value, spec: spec({ task_id: "t1", spec_id: "spB" }) };
    FakeEventSource.latest().emit("task", { task_id: "t1" });
    await new Promise((r) => setTimeout(r, 50));
    await user.click(screen.getByRole("button", { name: "Save spec" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts).toEqual(["spA"]);
  });
});
