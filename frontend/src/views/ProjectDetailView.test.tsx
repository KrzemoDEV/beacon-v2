import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Project } from "../api/client";
import { FakeEventSource, json, ledgerEntry, project, renderWithProviders, session } from "../test/fakes";
import { stubViewport } from "../test/viewport";
import { type Call, callsTo, serveProject } from "./project/projectKit";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const API = "/api/projects/demo";
const rich = () =>
  project({
    name: "Demo App",
    kb_path: "projects/demo",
    repos: ["github.com/example/one", "github.com/example/two"],
    review_guidelines: "- Money is integer\n- Every migration needs a downgrade",
    session_count: 4,
    sessions_by_status: { idle: 1, working: 1, waiting: 1, error: 1, done: 0 },
    pending_proposals: 2,
    created_at: new Date(Date.now() - 41 * 86_400_000).toISOString(),
  });

/** A project whose answers change as the page writes to it. */
function stateful(initial: Project) {
  const state = { current: initial };
  return {
    state,
    routes: {
      [`GET ${API}`]: () => state.current,
      [`PATCH ${API}`]: ({ body }: Call) => (state.current = { ...state.current, ...body }),
      [`POST ${API}/archive`]: () => (state.current = { ...state.current, archived_at: "2026-11-22T00:00:00Z" }),
      [`POST ${API}/unarchive`]: () => (state.current = { ...state.current, archived_at: null }),
    },
  };
}

test("an unknown slug says so and links back to the projects", async () => {
  serveProject({ routes: { "GET /api/projects/demo": () => json(404, { detail: "no project 'demo'" }) } });
  renderWithProviders("/projects/demo");
  expect(await screen.findByText("No project “demo”")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open the projects" })).toHaveAttribute("href", "/projects");
});

test("the project says it is loading, as a busy placeholder", async () => {
  serveProject({ routes: { "GET /api/projects/demo": () => new Promise<Response>(() => undefined) } });
  renderWithProviders("/projects/demo");
  expect((await screen.findByText("Loading the project")).closest("[aria-busy]")).not.toBeNull();
});

test("a failed load shows the error, and Retry reads the project again", async () => {
  let fail = true;
  serveProject({ routes: { "GET /api/projects/demo": () => (fail ? json(500, { detail: "database is down" }) : project()) } });
  renderWithProviders("/projects/demo");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("database is down");
  fail = false;
  await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("heading", { level: 1, name: /Demo/ })).toBeInTheDocument();
});

test("the header is the page's heading and carries the project's facts", async () => {
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo");

  expect(await screen.findByRole("heading", { level: 1, name: "Demo App demo" })).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  const facts = within(screen.getByRole("heading", { level: 1 }).closest("header")!);
  expect(facts.getByText("active")).toBeInTheDocument();
  expect(facts.getByText("2 to review")).toBeInTheDocument();
  expect(facts.getByText("projects/demo")).toBeInTheDocument();
  expect(facts.getByText("2 repositories")).toBeInTheDocument();
  expect(facts.getByText("4 sessions · 1 working")).toBeInTheDocument();
  expect(facts.getByText(/^created 41 d ago/)).toBeInTheDocument();
});

// ---- tabs --------------------------------------------------------------------------------------

test("seven tabs are links to the address, the open one is marked and the Review one counts what waits", async () => {
  serveProject({ project: rich() });
  const { router } = renderWithProviders("/projects/demo");
  const nav = await screen.findByRole("navigation", { name: "Project sections" });
  expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual([
    "Overview",
    "Ledger",
    "Current",
    "Review2",
    "Digest",
    "KB",
    "Knowledge",
  ]);
  expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");

  await userEvent.click(within(nav).getByRole("link", { name: "Ledger" }));
  expect(router.state.location.search).toBe("?tab=ledger");
  expect(within(nav).getByRole("link", { name: "Ledger" })).toHaveAttribute("aria-current", "page");
  expect(within(nav).getByRole("link", { name: "Overview" })).not.toHaveAttribute("aria-current");
});

test("Back returns to the tab that was open, and a link opens its tab", async () => {
  serveProject({ project: rich() });
  const { router } = renderWithProviders("/projects/demo");
  const nav = await screen.findByRole("navigation", { name: "Project sections" });
  await userEvent.click(within(nav).getByRole("link", { name: "Current" }));
  expect(router.state.location.search).toBe("?tab=current");
  await userEvent.click(within(nav).getByRole("link", { name: /^Review/ }));
  expect(router.state.location.search).toBe("?tab=review");

  await act(async () => {
    await router.navigate(-1);
  });
  await waitFor(() => expect(router.state.location.search).toBe("?tab=current"));
  await waitFor(() => expect(within(nav).getByRole("link", { name: "Current" })).toHaveAttribute("aria-current", "page"));
  await act(async () => {
    await router.navigate(-1);
  });
  await waitFor(() => expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page"));
});

test.each(["ledger", "current", "review", "digest", "kb", "knowledge"])("a link to ?tab=%s opens that tab after a reload", async (tab) => {
  serveProject({ project: rich() });
  renderWithProviders(`/projects/demo?tab=${tab}`);
  const nav = await screen.findByRole("navigation", { name: "Project sections" });
  const label = tab === "kb" ? "KB" : tab.charAt(0).toUpperCase() + tab.slice(1);
  // nosemgrep: detect-non-literal-regexp -- pattern built from code constants or escaped input, no ReDoS surface
  expect(within(nav).getByRole("link", { name: new RegExp(`^${label}`) })).toHaveAttribute("aria-current", "page");
  expect(within(nav).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page")).toHaveLength(1);
});

test("an unknown tab in the address opens Overview", async () => {
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo?tab=bogus");
  const nav = await screen.findByRole("navigation", { name: "Project sections" });
  expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
});

test("another tab starts without the filters of the one that was open", async () => {
  serveProject({ project: rich() });
  const { router } = renderWithProviders("/projects/demo?tab=ledger&type=decisions&status=needs_you");
  const nav = await screen.findByRole("navigation", { name: "Project sections" });
  await userEvent.click(within(nav).getByRole("link", { name: "Current" }));
  expect(router.state.location.search).toBe("?tab=current");
});

test("the Review tab mounts the project's review queue", async () => {
  const proposal = ledgerEntry({ type: "decision", subject: "db/pool", status: "proposed", summary: "Pool size 8", id: "01JBBBBBBBBBBBBBBBBBBBBBBB", seq: 2 });
  serveProject({
    project: rich(),
    routes: { "GET /api/ledger/review": () => [{ project: "demo", subject: "db/pool", proposal, accepted: null, kb_ref: null }] },
  });
  renderWithProviders("/projects/demo?tab=review");
  expect(await screen.findByText("Pool size 8")).toBeInTheDocument();
});

// ---- Overview ----------------------------------------------------------------------------------

test("the details are a read view: facts, and the review guidelines rendered", async () => {
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo");
  const details = await screen.findByRole("region", { name: "Details" });
  expect(within(details).getByText("Demo App")).toBeInTheDocument();
  expect(within(details).getByText("projects/demo")).toBeInTheDocument();
  expect(within(details).getByText("15 min (Beacon default)")).toBeInTheDocument();
  expect(within(details).getByText("41 days ago")).toBeInTheDocument();
  expect(within(details).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Money is integer", "Every migration needs a downgrade"]);
  expect(within(details).queryByRole("textbox")).toBeNull();
});

test("a project without guidelines or a KB path says so", async () => {
  serveProject({ project: project() });
  renderWithProviders("/projects/demo");
  const details = await screen.findByRole("region", { name: "Details" });
  expect(within(details).getByText("not linked")).toBeInTheDocument();
  expect(within(details).getByText("None: reviews use the built-in guidelines.")).toBeInTheDocument();
});

test("proposals that wait are named in a callout with the way to the Review tab", async () => {
  const proposal = ledgerEntry({ type: "decision", subject: "invoices/rounding", status: "proposed" });
  const accepted = ledgerEntry({ seq: 101 });
  serveProject({
    project: rich(),
    routes: { "GET /api/ledger/review": () => [{ project: "demo", subject: "invoices/rounding", proposal, accepted, kb_ref: null }] },
  });
  renderWithProviders("/projects/demo");
  const callout = (await screen.findByRole("heading", { name: "2 proposals wait for you" })).closest("section")!;
  expect(await within(callout).findByText(/invoices\/rounding would replace #101/)).toBeInTheDocument();
  expect(within(callout).getByRole("link", { name: "Open Review" })).toHaveAttribute("href", "/projects/demo?tab=review");
});

test("no callout when nothing waits", async () => {
  serveProject({ project: project() });
  renderWithProviders("/projects/demo");
  await screen.findByRole("region", { name: "Details" });
  expect(screen.queryByText(/wait for you/)).toBeNull();
});

test("the ledger at a glance counts proposals, subjects in force and entries, and links to the tab", async () => {
  serveProject({
    project: rich(),
    entries: [],
    counts: { total: 17, last_recorded_at: new Date(Date.now() - 9 * 60_000).toISOString(), by_type: {} },
    current: [
      { subject: "a", kb_ref: null, accepted: ledgerEntry(), pending: null, latest: null, latest_seq: 1, latest_type: "decision" },
      { subject: "b", kb_ref: null, accepted: null, pending: ledgerEntry(), latest: null, latest_seq: 2, latest_type: "decision" },
    ],
  });
  renderWithProviders("/projects/demo");
  const glance = await screen.findByRole("region", { name: "Ledger" });
  expect(await within(glance).findByText("17")).toBeInTheDocument();
  expect(within(glance).getByText("entries, last 9 min ago")).toBeInTheDocument();
  expect(within(glance).getByText("subject in force")).toBeInTheDocument();
  expect(within(glance).getByRole("link", { name: "Open ledger" })).toHaveAttribute("href", "/projects/demo?tab=ledger");
});

test("recent sessions show status, machine, what they said and the task, and each opens its session", async () => {
  serveProject({
    project: rich(),
    routes: {
      "GET /api/sessions": () => [
        session({ session_id: "s1", machine: "studio", status: "waiting", alerting: true, last_message: "Allow Bash: alembic upgrade head" }),
        session({ session_id: "s2", machine: "build-box", status: "idle", last_message: null }),
      ],
    },
  });
  renderWithProviders("/projects/demo");
  const sessions = await screen.findByRole("region", { name: "Recent sessions" });
  const rows = await within(sessions).findAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByText("waiting")).toBeInTheDocument();
  expect(within(rows[0]).getByText("studio")).toBeInTheDocument();
  expect(within(rows[0]).getByText(/alembic upgrade head/)).toBeInTheDocument();
  expect(within(rows[0]).getByRole("link", { name: "Open the session on studio" })).toHaveAttribute("href", "/sessions/s1");
  expect(within(rows[1]).getByText("idle")).toBeInTheDocument();
});

test("a project with no sessions says what makes one belong, and a failed read has Retry", async () => {
  let fail = true;
  serveProject({
    project: project(),
    routes: { "GET /api/sessions": () => (fail ? json(500, { detail: "sessions are unavailable" }) : []) },
  });
  renderWithProviders("/projects/demo");
  const sessions = await screen.findByRole("region", { name: "Recent sessions" });
  const alert = await within(sessions).findByRole("alert");
  expect(alert).toHaveTextContent("sessions are unavailable");
  fail = false;
  await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await within(sessions).findByText("No sessions in this project yet")).toBeInTheDocument();
});

// ---- Edit details ------------------------------------------------------------------------------

test("Edit saves only what changed, and the page shows it", async () => {
  const { state, routes } = stateful(rich());
  const calls = serveProject({ project: state.current, routes });
  renderWithProviders("/projects/demo");

  await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit Demo App" });
  const save = within(dialog).getByRole("button", { name: "Save changes" });
  expect(save).toBeDisabled();
  await userEvent.type(within(dialog).getByLabelText("Name"), " 2");
  await userEvent.click(within(dialog).getByRole("button", { name: /^Stale after/ }));
  await userEvent.click(await screen.findByRole("option", { name: "1 h" }));
  await userEvent.click(save);

  await waitFor(() => expect(callsTo(calls, "PATCH", API)).toHaveLength(1));
  expect(callsTo(calls, "PATCH", API)[0].body).toEqual({ name: "Demo App 2", stale_after_seconds: 3600 });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit Demo App" })).toBeNull());
  expect(await screen.findByRole("heading", { level: 1, name: "Demo App 2 demo" })).toBeInTheDocument();
});

test("Clear KB path is saved with the form as null, and empty guidelines go back to the built-in ones", async () => {
  const { state, routes } = stateful(rich());
  const calls = serveProject({ project: state.current, routes });
  renderWithProviders("/projects/demo");
  await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit Demo App" });

  await userEvent.click(within(dialog).getByRole("button", { name: "Clear KB path" }));
  expect(within(dialog).getByLabelText("KB path")).toHaveValue("");
  expect(within(dialog).getByText("The KB path is cleared when you save.")).toBeInTheDocument();
  await userEvent.clear(within(dialog).getByLabelText("Review guidelines"));
  await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));

  await waitFor(() => expect(callsTo(calls, "PATCH", API)).toHaveLength(1));
  expect(callsTo(calls, "PATCH", API)[0].body).toEqual({ kb_path: null, review_guidelines: null });
});

test("Check asks the KB about the path before it is saved, and says when the link is off", async () => {
  let off = false;
  const calls = serveProject({
    project: rich(),
    routes: {
      "GET /api/kb/validate": () =>
        off
          ? json(409, { detail: "KB off", code: "kb_off" })
          : { exists: true, path: "projects/demo", pages: 13, has_decisions: true, template_path: "projects/_templates/adr.md", overlaps: [] },
    },
  });
  renderWithProviders("/projects/demo");
  await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit Demo App" });

  await userEvent.click(within(dialog).getByRole("button", { name: "Check" }));
  expect(await within(dialog).findByText(/13 pages, has 30-Decisions\/, ADR template/)).toBeInTheDocument();
  const asked = callsTo(calls, "GET", "/api/kb/validate")[0].query;
  expect(asked.get("path")).toBe("projects/demo");
  expect(asked.get("project")).toBe("demo");

  off = true;
  await userEvent.type(within(dialog).getByLabelText("KB path"), "x");
  await userEvent.click(within(dialog).getByRole("button", { name: "Check" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("The KB link is off on this server, so a path cannot be checked.");
});

test("a refused save stays in the form, and closing a changed form asks first", async () => {
  serveProject({ project: rich(), routes: { "PATCH /api/projects/demo": () => json(422, { detail: "name is taken" }) } });
  renderWithProviders("/projects/demo");
  await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit Demo App" });
  await userEvent.type(within(dialog).getByLabelText("Name"), "x");
  await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("name is taken");

  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  const ask = await screen.findByRole("dialog", { name: "Discard your changes?" });
  await userEvent.click(within(ask).getByRole("button", { name: "Keep editing" }));
  expect(screen.getByRole("dialog", { name: "Edit Demo App" })).toBeInTheDocument();
  await userEvent.click(within(screen.getByRole("dialog", { name: "Edit Demo App" })).getByRole("button", { name: "Cancel" }));
  await userEvent.click(within(await screen.findByRole("dialog", { name: "Discard your changes?" })).getByRole("button", { name: "Discard changes" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

// ---- archive, unarchive, delete -----------------------------------------------------------------

test("Archive asks first from the menu, then the header offers Unarchive instead of Edit", async () => {
  const { state, routes } = stateful(rich());
  const calls = serveProject({ project: state.current, routes });
  renderWithProviders("/projects/demo");

  await userEvent.click(await screen.findByRole("button", { name: "More actions for this project" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Archive…" }));
  const dialog = await screen.findByRole("dialog", { name: "Archive Demo App?" });
  expect(dialog).toHaveTextContent(/read-only/);
  expect(callsTo(calls, "POST", `${API}/archive`)).toHaveLength(0);
  await userEvent.click(within(dialog).getByRole("button", { name: "Archive project" }));

  expect(await screen.findByRole("button", { name: "Unarchive" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  expect(callsTo(calls, "POST", `${API}/archive`)).toHaveLength(1);
  expect(screen.getByText("archived")).toBeInTheDocument();
  expect(screen.queryByText(/to review/)).toBeNull();
});

test("Archive from the danger zone asks the same question, and a refusal stays in the question", async () => {
  serveProject({ project: rich(), routes: { "POST /api/projects/demo/archive": () => json(500, { detail: "could not archive" }) } });
  renderWithProviders("/projects/demo");
  await userEvent.click(await screen.findByRole("button", { name: "Archive" }));
  const dialog = await screen.findByRole("dialog", { name: "Archive Demo App?" });
  await userEvent.click(within(dialog).getByRole("button", { name: "Archive project" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("could not archive");

  await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
});

test("an archived project says so, can be unarchived, and takes no repository, entry or proposal", async () => {
  const { state, routes } = stateful(rich());
  state.current = { ...state.current, archived_at: "2026-11-22T00:00:00Z" };
  const calls = serveProject({ project: state.current, routes });
  renderWithProviders("/projects/demo");

  expect(await screen.findByText("archived")).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 2, name: /^Archived .* ago$/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  expect(screen.queryByLabelText("Repository remote")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Remove / })).toBeNull();
  expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
  expect(screen.queryByText(/wait for you/)).toBeNull();
  expect(screen.getByRole("button", { name: "Delete project" })).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Unarchive" }));
  expect(await screen.findByRole("button", { name: "Edit" })).toBeInTheDocument();
  expect(callsTo(calls, "POST", `${API}/unarchive`)).toHaveLength(1);
});

test("the menu copies the slug", async () => {
  const user = userEvent.setup();
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo");
  await user.click(await screen.findByRole("button", { name: "More actions for this project" }));
  await user.click(await screen.findByRole("menuitem", { name: "Copy slug" }));
  expect(await navigator.clipboard.readText()).toBe("demo");
});

test("delete needs the slug typed, then returns to the list", async () => {
  const calls = serveProject({
    project: project(),
    routes: {
      "DELETE /api/projects/demo": () => json(204, null),
      "GET /api/projects": () => [],
      "GET /api/repos/unassigned": () => [],
    },
  });
  const { router } = renderWithProviders("/projects/demo");
  const button = await screen.findByRole("button", { name: "Delete project" });
  expect(button).toBeDisabled();
  const field = screen.getByRole("textbox", { name: "Type demo to confirm" });
  expect(field).toHaveAccessibleDescription(/The ledger and its history go too/);
  await userEvent.type(field, "dem");
  expect(button).toBeDisabled();
  await userEvent.type(field, "o");
  expect(button).toBeEnabled();
  await userEvent.click(button);

  await waitFor(() => expect(router.state.location.pathname).toBe("/projects"));
  const call = callsTo(calls, "DELETE", API)[0];
  expect(call.query.get("confirm")).toBe("demo");
});

test("a refused delete stays on the page and says why", async () => {
  serveProject({
    project: project(),
    routes: {
      "DELETE /api/projects/demo": () => json(409, { detail: "project 'demo' has 1 unfinished task(s)", code: "project_has_open_tasks" }),
    },
  });
  const { router } = renderWithProviders("/projects/demo");
  await userEvent.type(await screen.findByRole("textbox", { name: "Type demo to confirm" }), "demo");
  await userEvent.click(screen.getByRole("button", { name: "Delete project" }));

  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This project still has unfinished tasks. Cancel or finish them on the board, then delete it.",
  );
  expect(router.state.location.pathname).toBe("/projects/demo");
});

// ---- repositories ------------------------------------------------------------------------------

test("a repository is added by its remote, and one already in another project is refused with the reason", async () => {
  const { state, routes } = stateful(rich());
  const calls = serveProject({
    project: state.current,
    routes: {
      ...routes,
      [`POST ${API}/repos`]: ({ body }) => {
        const remote = String(body?.remote_url);
        if (remote.includes("taken")) return json(409, { detail: "taken", code: "repo_taken" });
        return (state.current = { ...state.current, repos: [...state.current.repos, remote] });
      },
    },
  });
  renderWithProviders("/projects/demo");
  const field = await screen.findByLabelText("Repository remote");

  await userEvent.type(field, "github.com/example/taken{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("github.com/example/taken already belongs to another project. Remove it there first.");

  await userEvent.clear(field);
  await userEvent.type(field, "github.com/example/three{Enter}");
  expect(await screen.findByText("github.com/example/three")).toBeInTheDocument();
  expect(callsTo(calls, "POST", `${API}/repos`).at(-1)?.body).toEqual({ remote_url: "github.com/example/three" });
  expect(field).toHaveValue("");
});

test("removing a repository asks first, then lists the others and puts the focus in the add field", async () => {
  const { state, routes } = stateful(rich());
  const calls = serveProject({
    project: state.current,
    routes: {
      ...routes,
      [`DELETE ${API}/repos`]: () => (state.current = { ...state.current, repos: ["github.com/example/two"] }),
    },
  });
  renderWithProviders("/projects/demo");

  await userEvent.click(await screen.findByRole("button", { name: "Remove github.com/example/one" }));
  const dialog = await screen.findByRole("dialog", { name: "Remove github.com/example/one?" });
  expect(callsTo(calls, "DELETE", `${API}/repos`)).toHaveLength(0);
  await userEvent.click(within(dialog).getByRole("button", { name: "Remove repository" }));

  await waitFor(() => expect(screen.queryByText("github.com/example/one")).toBeNull());
  expect(callsTo(calls, "DELETE", `${API}/repos`)[0].query.get("remote")).toBe("github.com/example/one");
  await waitFor(() => expect(screen.getByLabelText("Repository remote")).toHaveFocus());
});

test("a project with no repositories says what to do", async () => {
  serveProject({ project: project() });
  renderWithProviders("/projects/demo");
  expect(await screen.findByText("No repositories yet")).toBeInTheDocument();
});

// ---- the phone ---------------------------------------------------------------------------------

test("on a phone Edit details is a full-width row under the header, and sessions come first", async () => {
  stubViewport(true);
  serveProject({ project: rich(), routes: { "GET /api/sessions": () => [session({ last_message: "running the tests" })] } });
  renderWithProviders("/projects/demo");
  expect(await screen.findByRole("button", { name: "Edit details" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Back to Projects" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Ledger" })).toBeNull();
  const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
  expect(headings.indexOf("Recent sessions")).toBeLessThan(headings.indexOf("Details"));
});

test("a Knowledge chunk opened on a phone is a page of its own: no header, no tabs", async () => {
  stubViewport(true);
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo?tab=knowledge&item=4812");
  await waitFor(() => expect(screen.queryByText("Loading the project")).toBeNull());
  expect(screen.queryByRole("navigation", { name: "Project sections" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Edit details" })).toBeNull();
  // The header is gone, but the page keeps its one h1 (the chunk below it starts at h3).
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});

test("the same address on a desktop keeps the header and tabs around the chunk", async () => {
  serveProject({ project: rich() });
  renderWithProviders("/projects/demo?tab=knowledge&item=4812");
  expect(await screen.findByRole("navigation", { name: "Project sections" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: /Demo App/ })).toBeInTheDocument();
});
