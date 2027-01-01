import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import { stubViewport } from "../test/viewport";
import { FakeEventSource, json, project, renderWithProviders, routeFetch } from "../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const minutesAgo = (n: number) => new Date(Date.now() - n * 60_000).toISOString();

const payments = {
  git_remote: "github.com/example/payments-sdk",
  event_count: 214,
  last_seen_at: minutesAgo(120),
  example_cwd: "/home/dev/payments-sdk",
};
const infra = {
  git_remote: "github.com/example/infra-terraform",
  event_count: 1,
  last_seen_at: minutesAgo(3000),
  example_cwd: null,
};

const billing = project({
  project_id: "p1",
  slug: "billing-api",
  name: "Billing API",
  kb_path: "projects/billing-api",
  kb_shared: 4,
  repos: ["github.com/example/billing-api", "github.com/example/billing-workers"],
  open_tasks: 5,
  pending_proposals: 2,
  oldest_pending_at: minutesAgo(30 * 60),
  sessions_by_status: { idle: 1, working: 1, ready: 0, waiting: 1, error: 1, done: 0 },
  session_count: 4,
});
const docs = project({
  project_id: "p2",
  slug: "docs-site",
  name: "Docs site",
  kb_path: null,
  repos: ["github.com/example/docs-site"],
});
const old = project({
  project_id: "p3",
  slug: "ledger-sync",
  name: "Ledger sync",
  archived_at: minutesAgo(9000),
});

function mockApi(projects = [billing, docs, old], repos = [payments, infra], extra: Parameters<typeof routeFetch>[0] = {}) {
  return routeFetch({
    "GET /api/projects": () => json(200, projects),
    "GET /api/repos/unassigned": () => json(200, repos),
    ...extra,
  });
}

const rowOf = async (name: string) => within((await screen.findByRole("link", { name })).closest("li")!);

describe("the list", () => {
  test("a row names the project, its KB, repositories, sessions by status and the three counts", async () => {
    mockApi();
    renderWithProviders("/projects");
    const row = await rowOf("Billing API");
    expect(screen.getByRole("link", { name: "Billing API" })).toHaveAttribute("href", "/projects/billing-api");
    expect(row.getByText("billing-api")).toBeInTheDocument();
    expect(row.getByText("KB linked")).toBeInTheDocument();
    expect(row.getByText("2 repos: billing-api, billing-workers")).toBeInTheDocument();
    expect(row.getByRole("img", { name: /Sessions of billing-api: .*1 working.*1 waiting.*1 error.*1 idle/ })).toBeInTheDocument();
    expect(row.getByText("Open tasks").nextSibling).toHaveTextContent("5");
    expect(row.getByText("Proposals").nextSibling).toHaveTextContent("2");
    expect(row.getByText("KB pages").nextSibling).toHaveTextContent("4");

    // No KB path: the word says so, the page count is none, and a lone repository named like the slug is not repeated.
    const bare = await rowOf("Docs site");
    expect(bare.getByText("No KB")).toBeInTheDocument();
    expect(bare.getByText("KB pages").nextSibling).toHaveTextContent(/none/);
    expect(bare.queryByText(/repo:/)).toBeNull();
    expect(bare.getByText("No sessions yet")).toBeInTheDocument();
  });

  test("what needs you comes first, and the page's one yellow action is New project", async () => {
    mockApi([docs, billing]);
    renderWithProviders("/projects");
    await screen.findByRole("link", { name: "Billing API" });
    const names = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(names.indexOf("Billing API")).toBeLessThan(names.indexOf("Docs site"));
    expect(screen.getByRole("button", { name: "New project" })).toBeInTheDocument();
    // A project asks for nothing: no button on a row.
    expect(within(screen.getByRole("region", { name: "Active projects" })).queryAllByRole("button", { name: /Open|Accept/ })).toHaveLength(0);
  });

  test("the headline numbers count active projects, proposals waiting and unassigned repositories", async () => {
    mockApi();
    renderWithProviders("/projects");
    const tile = async (name: string) => within(await screen.findByRole("group", { name }));
    expect((await tile("Projects")).getByText("+1 archived")).toBeInTheDocument();
    const proposals = await tile("Proposals waiting");
    expect(proposals.getByText("2")).toBeInTheDocument();
    expect(proposals.getByText(/oldest 30 h · billing-api/)).toBeInTheDocument();
    expect((await tile("Unassigned repos")).getByText("2")).toBeInTheDocument();
  });

  test("archived projects are one line until Show", async () => {
    mockApi();
    renderWithProviders("/projects");
    const toggle = await screen.findByRole("button", { name: /Archived/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("link", { name: "Ledger sync" })).toBeNull();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(within((await rowOf("Ledger sync")).getByText("archived").closest("li")!).getByText("archived")).toBeInTheDocument();
  });
});

describe("the filter", () => {
  test("lives in the address and narrows the rows; an empty result offers all projects", async () => {
    mockApi([billing, docs]);
    const { router } = renderWithProviders("/projects");
    await screen.findByRole("link", { name: "Docs site" });
    await userEvent.click(screen.getByRole("radio", { name: /Waiting on you/ }));
    expect(router.state.location.search).toBe("?show=waiting");
    expect(screen.queryByRole("link", { name: "Docs site" })).toBeNull();
    expect(screen.getByRole("link", { name: "Billing API" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: /No KB/ }));
    expect(router.state.location.search).toBe("?show=nokb");
    expect(screen.queryByRole("link", { name: "Billing API" })).toBeNull();
  });

  test("a filter with no match says so and Show all projects clears it", async () => {
    mockApi([docs]);
    const { router } = renderWithProviders("/projects?show=waiting");
    expect(await screen.findByText("No project matches")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show all projects" }));
    expect(router.state.location.search).toBe("");
    expect(await screen.findByRole("link", { name: "Docs site" })).toBeInTheDocument();
  });
});

describe("states", () => {
  test("loading shows busy skeletons, never the empty sentence", () => {
    routeFetch({
      "GET /api/projects": () => new Promise<Response>(() => undefined),
      "GET /api/repos/unassigned": () => json(200, []),
    });
    renderWithProviders("/projects");
    expect(screen.getByText("Loading projects")).toBeInTheDocument();
    expect(screen.queryByText("No projects yet")).toBeNull();
  });

  test("a failed load is an error with Retry, and Retry reads it again", async () => {
    let fail = true;
    routeFetch({
      "GET /api/projects": () => (fail ? json(500, { detail: "database is down" }) : json(200, [docs])),
      "GET /api/repos/unassigned": () => json(200, []),
    });
    renderWithProviders("/projects");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load projects");
    expect(screen.queryByText("No projects yet")).toBeNull();
    fail = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: "Docs site" })).toBeInTheDocument();
  });

  test("with no project the empty state holds the only New project button", async () => {
    mockApi([], []);
    renderWithProviders("/projects");
    expect(await screen.findByText("No projects yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "New project" })).toHaveLength(1);
    expect(screen.getByText(/None yet\. They appear here/)).toBeInTheDocument();
  });
});

describe("New project", () => {
  async function open() {
    await userEvent.click(await screen.findByRole("button", { name: "New project" }));
    return within(await screen.findByRole("dialog", { name: "New project" }));
  }

  test("one request creates it with its repositories, guidelines and stale threshold, and the list shows it", async () => {
    let projects = [docs];
    const fetchMock = mockApi(undefined, [payments, infra], {
      "GET /api/projects": () => json(200, projects),
      "POST /api/projects": (init) => {
        const body = JSON.parse(String(init?.body)) as { slug: string; name: string };
        projects = [...projects, project({ project_id: "p9", slug: body.slug, name: body.name })];
        return json(201, projects[projects.length - 1]);
      },
    });
    renderWithProviders("/projects");
    const modal = await open();

    await userEvent.type(modal.getByLabelText("Name"), "Payments SDK");
    // The slug follows the name until it is typed in.
    expect(modal.getByLabelText("Slug")).toHaveValue("payments-sdk");
    await userEvent.type(modal.getByLabelText("KB path"), "projects/payments-sdk");
    await userEvent.type(modal.getByLabelText("Review guidelines"), "- Public API: no breaking change");
    await userEvent.click(modal.getByRole("checkbox", { name: /payments-sdk/ }));
    await userEvent.click(modal.getByRole("button", { name: /Stale after/ }));
    await userEvent.click(await screen.findByRole("option", { name: "1 h" }));
    await userEvent.click(modal.getByRole("button", { name: "Create project" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New project" })).toBeNull());
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects",
      expect.objectContaining({
        body: JSON.stringify({
          slug: "payments-sdk",
          name: "Payments SDK",
          kb_path: "projects/payments-sdk",
          review_guidelines: "- Public API: no breaking change",
          repos: ["github.com/example/payments-sdk"],
          stale_after_seconds: 3600,
        }),
      }),
    );
    expect(await screen.findByRole("link", { name: "Payments SDK" })).toBeInTheDocument();
  });

  test("closing a form with typed text asks first; Keep editing keeps it, Discard changes closes", async () => {
    mockApi();
    renderWithProviders("/projects");
    const modal = await open();
    await userEvent.type(modal.getByLabelText("Name"), "Half typed");
    await userEvent.click(modal.getByRole("button", { name: "Cancel" }));
    const ask = await screen.findByRole("dialog", { name: "Discard your changes?" });
    await userEvent.click(within(ask).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("dialog", { name: "New project" })).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toHaveValue("Half typed");

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Discard your changes?" })).getByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New project" })).toBeNull());
  });

  test("an untouched form closes without asking", async () => {
    mockApi();
    renderWithProviders("/projects");
    const modal = await open();
    await userEvent.click(modal.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New project" })).toBeNull());
    expect(screen.queryByRole("dialog", { name: "Discard your changes?" })).toBeNull();
  });

  test("optional fields are left out of the request when empty", async () => {
    const fetchMock = mockApi([docs], [], { "POST /api/projects": () => json(201, project({ slug: "x" })) });
    renderWithProviders("/projects");
    const modal = await open();
    await userEvent.type(modal.getByLabelText("Name"), "Tiny");
    await userEvent.click(modal.getByRole("button", { name: "Create project" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/projects",
        expect.objectContaining({ body: JSON.stringify({ slug: "tiny", name: "Tiny", repos: [] }) }),
      ),
    );
  });

  test("a bad slug is refused before sending, and Create waits for a valid one", async () => {
    mockApi();
    renderWithProviders("/projects");
    const modal = await open();
    await userEvent.type(modal.getByLabelText("Name"), "Thing");
    await userEvent.clear(modal.getByLabelText("Slug"));
    await userEvent.type(modal.getByLabelText("Slug"), "Not Valid");
    expect(modal.getByText(/Lowercase letters, digits and dashes/)).toBeInTheDocument();
    expect(modal.getByRole("button", { name: "Create project" })).toBeDisabled();
  });

  test.each([
    ["taken", 409, { detail: "project 'taken' already exists" }, "already exists"],
    // Two creates of the same slug at once: the loser may come back as a plain server error.
    ["race", 500, { detail: "Internal Server Error" }, "Internal Server Error"],
  ])("a refused create (%s) is shown in the window and the form is kept", async (_name, status, body, text) => {
    mockApi([docs], [], { "POST /api/projects": () => json(status, body) });
    renderWithProviders("/projects");
    const modal = await open();
    await userEvent.type(modal.getByLabelText("Name"), "Taken");
    await userEvent.click(modal.getByRole("button", { name: "Create project" }));
    expect(await modal.findByRole("alert")).toHaveTextContent(text);
    expect(modal.getByLabelText("Name")).toHaveValue("Taken");
    expect(screen.getByRole("dialog", { name: "New project" })).toBeInTheDocument();
  });
});

describe("Unassigned repositories", () => {
  async function addTo(repo: string, projectName: string) {
    await userEvent.click(await screen.findByRole("button", { name: `Add to project: ${repo}` }));
    const overlay = within(await screen.findByRole("dialog", { name: "Add to project" }));
    // nosemgrep: detect-non-literal-regexp -- pattern built from code constants or escaped input, no ReDoS surface
    await userEvent.click(overlay.getByRole("radio", { name: new RegExp(projectName) }));
    return overlay;
  }

  test("each row says what was seen, as text", async () => {
    mockApi([billing], [{ ...payments, example_cwd: "/home/dev/\nrm -rf /" }, infra]);
    renderWithProviders("/projects");
    const row = within((await screen.findByText("payments-sdk")).closest("li")!);
    expect(row.getByText("github.com/example/payments-sdk")).toBeInTheDocument();
    expect(row.getByText("214 events")).toBeInTheDocument();
    // A directory a session reported shows its control characters written out.
    expect(row.getByText("/home/dev/\\nrm -rf /")).toBeInTheDocument();
  });

  test("adding one posts the remote, the row goes and the focus moves to the next row's button", async () => {
    let repos = [payments, infra];
    const fetchMock = mockApi([billing], undefined, {
      "GET /api/repos/unassigned": () => json(200, repos),
      "POST /api/projects/billing-api/repos": () => {
        repos = [infra];
        return json(200, billing);
      },
    });
    renderWithProviders("/projects");
    const overlay = await addTo("payments-sdk", "Billing API");
    await userEvent.click(overlay.getByRole("button", { name: "Add to Billing API" }));

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/projects/billing-api/repos",
      expect.objectContaining({ body: JSON.stringify({ remote_url: payments.git_remote }) }),
    );
    await waitFor(() => expect(screen.queryByText("payments-sdk")).toBeNull());
    await waitFor(() => expect(screen.getByRole("button", { name: "Add to project: infra-terraform" })).toHaveFocus());
  });

  test("a refusal (the repository is taken) stays in the overlay", async () => {
    mockApi([billing], undefined, {
      "POST /api/projects/billing-api/repos": () =>
        json(409, { detail: "github.com/example/payments-sdk already belongs to another project", code: "repo_taken" }),
    });
    renderWithProviders("/projects");
    const overlay = await addTo("payments-sdk", "Billing API");
    await userEvent.click(overlay.getByRole("button", { name: "Add to Billing API" }));
    expect(await overlay.findByRole("alert")).toHaveTextContent("already belongs to another project");
    expect(screen.getByRole("dialog", { name: "Add to project" })).toBeInTheDocument();
  });

  test("archived projects cannot take a repository", async () => {
    mockApi([billing, old], [payments]);
    renderWithProviders("/projects");
    await userEvent.click(await screen.findByRole("button", { name: "Add to project: payments-sdk" }));
    const overlay = within(await screen.findByRole("dialog", { name: "Add to project" }));
    expect(overlay.getByRole("radio", { name: /Billing API/ })).toBeInTheDocument();
    expect(overlay.queryByRole("radio", { name: /Ledger sync/ })).toBeNull();
  });
});

describe("a phone", () => {
  beforeEach(() => stubViewport(true));

  test("goes straight to the list: no totals and no filter tabs, and a ?show= link hides nothing", async () => {
    mockApi([billing, docs]);
    renderWithProviders("/projects?show=waiting");
    expect(await screen.findByRole("link", { name: "Docs site" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Proposals waiting" })).toBeNull();
    expect(screen.queryByRole("radiogroup", { name: "Show projects" })).toBeNull();
    expect(screen.getByText("2 projects · 2 proposals waiting")).toBeInTheDocument();
  });
});
