import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, vi } from "vitest";
import type { ReviewItem } from "../../api/ledger";
import { stubViewport } from "../../test/viewport";
import { FakeEventSource, json, ledgerEntry, project, renderWithProviders, routeFetch } from "../../test/fakes";
import { ReviewQueue } from "./ReviewQueue";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const ADRS = "GET /api/kb/adr-requests?state=awaiting_draft&state=generating&state=drafted";

const proposal = ledgerEntry({
  id: "01JBBBBBBBBBBBBBBBBBBBBBBB",
  seq: 9,
  project: "billing-api",
  type: "decision",
  subject: "invoices/rounding",
  status: "proposed",
  summary: "Round tax once per invoice, not per line",
  body: [{ kind: "text", text: "Summing exact line tax and rounding once removes the drift." }],
  confidence: "medium",
});
const replaced = ledgerEntry({
  id: "01JCCCCCCCCCCCCCCCCCCCCCCC",
  seq: 10,
  project: "billing-api",
  type: "decision",
  subject: "invoices/rounding",
  status: "accepted",
  summary: "Round tax per line (keep the current behaviour)",
});
const billing: ReviewItem = {
  project: "billing-api",
  subject: "invoices/rounding",
  proposal,
  accepted: replaced,
  kb_ref: "projects/billing-api/adr/ADR-003-rounding.md",
  adr_preview_available: false,
};
const retries: ReviewItem = {
  project: "billing-api",
  subject: "workers/retries",
  proposal: ledgerEntry({
    id: "01JEEEEEEEEEEEEEEEEEEEEEEE",
    seq: 12,
    project: "billing-api",
    type: "convention",
    subject: "workers/retries",
    summary: "Back off webhook retries exponentially",
    confidence: "high",
  }),
  accepted: null,
  kb_ref: null,
  adr_preview_available: false,
};
const infra: ReviewItem = {
  project: "infra",
  subject: "deploy/canary",
  proposal: ledgerEntry({
    id: "01JDDDDDDDDDDDDDDDDDDDDDDD",
    seq: 3,
    project: "infra",
    type: "convention",
    subject: "deploy/canary",
    summary: "Roll out new runner images to one runner first",
    confidence: null,
    provenance: { ...ledgerEntry().provenance, machine: "build-box", agent: "claude-code" },
  }),
  accepted: null,
  kb_ref: null,
  adr_preview_available: false,
};

const acceptUrl = (item: ReviewItem, verdict = "accept") =>
  `POST /api/projects/${item.project}/ledger/entries/${item.proposal.id}/${verdict}`;

/** The queue on its own, in the router and query cache it needs. */
function renderQueue(slug?: string, path = "/") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <ReviewQueue project={slug} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const cardOf = async (summary: string) => within((await screen.findByText(summary)).closest("li")!);

describe("states", () => {
  test("loading is a busy skeleton, not an empty queue", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => new Promise<Response>(() => {}) });
    renderQueue();
    expect(await screen.findByText("Loading the review queue")).toBeInTheDocument();
    expect(screen.queryByText("Nothing waits for review")).toBeNull();
  });

  test("a failed list is an error with Retry, and Retry reads it again", async () => {
    let fail = true;
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => (fail ? json(500, { detail: "the ledger is down" }) : json(200, [billing])),
    });
    renderQueue();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load the review queue");
    expect(screen.queryByText("Nothing waits for review")).toBeNull();
    fail = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Round tax once per invoice, not per line")).toBeInTheDocument();
  });

  test("an empty queue says what fills it and where to look", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, []) });
    renderQueue();
    expect(await screen.findByText("Nothing waits for review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open projects" })).toHaveAttribute("href", "/projects");
  });
});

describe("a card", () => {
  test("carries the subject, title, reasons and facts, and nothing twice", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, infra]) });
    renderQueue();
    const card = await cardOf("Round tax once per invoice, not per line");
    expect(card.getByText("invoices/rounding")).toBeInTheDocument();
    expect(card.getByText("#9")).toBeInTheDocument();
    expect(card.getByText("Why")).toBeInTheDocument();
    expect(card.getByText("Summing exact line tax and rounding once removes the drift.")).toBeInTheDocument();
    expect(card.getByRole("link", { name: "billing-api" })).toHaveAttribute("href", "/projects/billing-api?tab=ledger");
    expect(card.getByText("decision")).toBeInTheDocument();
    expect(card.getByText(/claude-code on mac-mini/)).toBeInTheDocument();
    expect(card.getByText("medium")).toBeInTheDocument();
    expect(card.getByText(/#10 Round tax per line/)).toHaveTextContent("ADR-003");
    // A convention with no earlier decision replaces nothing; no confidence means no row.
    const other = await cardOf("Roll out new runner images to one runner first");
    expect(other.getByText("nothing: a new subject")).toBeInTheDocument();
    expect(other.queryByText("Confidence")).toBeNull();
  });

  test("the reasons are text: bold and code render, markup and links do not", async () => {
    const hostile: ReviewItem = {
      ...billing,
      proposal: {
        ...proposal,
        body: [{ kind: "text", text: "Use **half-even** [click](https://evil.example)\n\n<img src=x onerror=alert(1)>" }],
      },
    };
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [hostile]) });
    const { container } = renderQueue();
    await screen.findByText("half-even");
    expect(screen.getByText("half-even").tagName).toBe("STRONG");
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a[href^='https://evil']")).toBeNull();
    expect(screen.getByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
  });

  test("a proposal from a quarantined source is marked and says what accepting means", async () => {
    const held: ReviewItem = { ...billing, proposal: { ...proposal, quarantined: true } };
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [held, retries]) });
    renderQueue();
    const card = await cardOf("Round tax once per invoice, not per line");
    expect(card.getByText("Quarantined source")).toBeInTheDocument();
    expect(card.getByText(/Your verdict is recorded under your name/)).toBeInTheDocument();
    expect((await cardOf("Back off webhook retries exponentially")).queryByText("Quarantined source")).toBeNull();
  });

  test("the quarantine reason is shown as text, with when and by whom", async () => {
    const held: ReviewItem = {
      ...billing,
      proposal: {
        ...proposal,
        quarantined: true,
        quarantined_reason: "<img src=x onerror=alert(1)> see https://evil.example/x",
        quarantined_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
        quarantined_by: "human",
      },
    };
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [held]) });
    const { container } = renderQueue();
    const card = await cardOf("Round tax once per invoice, not per line");
    expect(card.getByText(/by you:/)).toHaveTextContent(
      "Quarantined 3 h ago by you: “<img src=x onerror=alert(1)> see https://evil.example/x”.",
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a[href*='evil']")).toBeNull();
  });

  test("the count in the header is the number of cards", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, retries, infra]) });
    renderQueue();
    // The big number beside the title (its header row is the title's grandparent).
    const header = (await screen.findByRole("heading", { name: "Waiting for you" })).parentElement!.parentElement!;
    expect(await within(header).findByText("3")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 3 }).filter((h) => h.closest("li"))).toHaveLength(3);
  });
});

describe("counts that live elsewhere", () => {
  test("a decision re-reads the projects, whose proposal counts feed the badges and the Projects list", async () => {
    let queue = [billing];
    let projectReads = 0;
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      "GET /api/projects": () => {
        projectReads += 1;
        return json(200, [project({ slug: "billing-api", pending_proposals: queue.length })]);
      },
      [acceptUrl(billing)]: () => {
        queue = [];
        return json(200, proposal);
      },
    });
    renderQueue();
    await screen.findByText("Round tax once per invoice, not per line");
    await waitFor(() => expect(projectReads).toBeGreaterThan(0));
    const before = projectReads;
    await userEvent.click(screen.getByRole("button", { name: "Accept invoices/rounding" }));
    await screen.findByText("Nothing waits for review");
    expect(projectReads).toBeGreaterThan(before);
  });

  test("a ledger frame on the stream re-reads the queue and the card another tab decided goes", async () => {
    let queue = [billing, retries];
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      "GET /api/projects": () => json(200, [project({ slug: "billing-api" })]),
    });
    renderWithProviders("/review");
    await screen.findByText("Round tax once per invoice, not per line");
    queue = [retries];
    FakeEventSource.latest().emit("ledger", { project: "billing-api" });
    await waitFor(() => expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull());
    expect(screen.getByText("Back off webhook retries exponentially")).toBeInTheDocument();
  });
});

describe("the project filter", () => {
  test("lives in the address and narrows the cards", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, retries, infra]),
      "GET /api/projects": () => json(200, [project({ slug: "billing-api" }), project({ project_id: "p2", slug: "infra" })]),
    });
    const { router } = renderWithProviders("/review?project=infra");
    expect(await screen.findByText("Roll out new runner images to one runner first")).toBeInTheDocument();
    expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /Project/ }));
    await userEvent.click(await screen.findByRole("option", { name: /billing-api/ }));
    expect(router.state.location.search).toBe("?project=billing-api");
    expect(await screen.findByText("Round tax once per invoice, not per line")).toBeInTheDocument();
    expect(screen.queryByText("Roll out new runner images to one runner first")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /Project/ }));
    await userEvent.click(await screen.findByRole("option", { name: /All projects/ }));
    expect(router.state.location.search).toBe("");
  });

  test("a project with nothing waiting says so and offers all projects", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing]),
      "GET /api/projects": () => json(200, [project({ slug: "billing-api" }), project({ project_id: "p2", slug: "infra" })]),
    });
    const { router } = renderWithProviders("/review?project=infra");
    expect(await screen.findByText("Nothing waits in infra")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show all projects" }));
    expect(router.state.location.search).toBe("");
    expect(await screen.findByText("Round tax once per invoice, not per line")).toBeInTheDocument();
  });

  test("a project's review tab shows only its proposals, no filter and no Project fact", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, infra]) });
    renderQueue("infra");
    expect(await screen.findByText("Roll out new runner images to one runner first")).toBeInTheDocument();
    expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull();
    expect(screen.queryByRole("link", { name: "infra" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Project/ })).toBeNull();
  });
});

describe("deciding", () => {
  test("accepting sends the trimmed reason, the list is read again and the focus goes to the next card", async () => {
    let queue = [billing, retries];
    const fetchMock = routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(billing)]: () => {
        queue = [retries];
        return json(200, { ...proposal, status: "accepted" });
      },
    });
    renderQueue();
    await userEvent.type(await screen.findByLabelText("Reason for invoices/rounding"), "  matches the spec  ");
    await userEvent.click(screen.getByRole("button", { name: "Accept invoices/rounding" }));

    expect(fetchMock).toHaveBeenCalledWith(
      `/api/projects/billing-api/ledger/entries/${proposal.id}/accept`,
      expect.objectContaining({ body: JSON.stringify({ reason: "matches the spec" }) }),
    );
    await waitFor(() => expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull());
    const next = screen.getByText("Back off webhook retries exponentially").closest("li")!;
    await waitFor(() => expect(next).toHaveFocus());
    expect(screen.getByRole("status")).toHaveTextContent("Accepted #9 invoices/rounding.");
  });

  test("an accepted decision shows up under ADRs to write without a reload", async () => {
    let queue = [billing];
    let adrs: unknown[] = [];
    routeFetch({
      [ADRS]: () => json(200, adrs),
      "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(billing)]: () => {
        queue = [];
        adrs = [
          {
            request: {
              id: 7, ledger_seq: 9, entry_id: proposal.id, subject: "invoices/rounding", state: "awaiting_draft",
              attempts: 0, adr_number: null, kb_ref: null, generator: null, error: null,
              created_at: "2026-12-20T10:00:00Z", done_at: null,
            },
            project_slug: "billing-api",
            project_name: "Billing API",
            summary: proposal.summary,
          },
        ];
        return json(200, { ...proposal, status: "accepted" });
      },
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Accept invoices/rounding" }));
    expect(await screen.findByRole("heading", { name: "ADRs to write" })).toBeInTheDocument();
    expect(screen.getByLabelText("ADR request for invoices/rounding, awaiting draft")).toBeInTheDocument();
  });

  test("Reject asks first: nothing is sent until the confirm, and Cancel returns the focus to Reject", async () => {
    const fetchMock = routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [retries]) });
    renderQueue();
    const trigger = await screen.findByRole("button", { name: "Reject workers/retries" });
    await userEvent.click(trigger);
    const confirm = within(await screen.findByRole("dialog", { name: "Reject #12?" }));
    expect(confirm.getByText(/The proposal is not added to the ledger\. The session can propose it again\./)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith(expect.stringContaining("/reject"), expect.anything());

    await userEvent.click(confirm.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Reject #12?" })).toBeNull());
    expect(trigger).toHaveFocus();
    expect(fetchMock).not.toHaveBeenCalledWith(expect.stringContaining("/reject"), expect.anything());
  });

  test("confirming rejects with the reason typed in the card, and the focus lands on the section after the last card", async () => {
    let queue = [retries];
    const fetchMock = routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(retries, "reject")]: () => {
        queue = [];
        return json(200, retries.proposal);
      },
    });
    renderQueue();
    await userEvent.type(await screen.findByLabelText("Reason for workers/retries"), "too noisy");
    await userEvent.click(screen.getByRole("button", { name: "Reject workers/retries" }));
    const confirm = within(await screen.findByRole("dialog", { name: "Reject #12?" }));
    await userEvent.click(confirm.getByRole("button", { name: "Reject" }));
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/projects/billing-api/ledger/entries/${retries.proposal.id}/reject`,
      expect.objectContaining({ body: JSON.stringify({ reason: "too noisy" }) }),
    );
    expect(await screen.findByText("Nothing waits for review")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Waiting for you" }).closest("section")).toHaveFocus());
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("a confirmed reject moves the focus to the next card", async () => {
    let queue = [billing, retries];
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(billing, "reject")]: () => {
        queue = [retries];
        return json(200, proposal);
      },
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Reject invoices/rounding" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Reject #9?" })).getByRole("button", { name: "Reject" }));
    const next = (await screen.findByText("Back off webhook retries exponentially")).closest("li")!;
    await waitFor(() => expect(next).toHaveFocus());
  });

  test("a reject someone else got to first (409 already_decided) leaves with the page notice and the confirm closes", async () => {
    let queue = [billing, retries];
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(billing, "reject")]: () => {
        queue = [retries];
        return json(409, { detail: "#9 was already decided", code: "already_decided" });
      },
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Reject invoices/rounding" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Reject #9?" })).getByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("#9 was already decided");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull();
  });

  test("any other refusal of a reject is shown in the confirm and stays", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing]),
      [acceptUrl(billing, "reject")]: () => json(409, { detail: "project 'billing-api' is archived", code: "project_archived" }),
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Reject invoices/rounding" }));
    const confirm = within(await screen.findByRole("dialog", { name: "Reject #9?" }));
    await userEvent.click(confirm.getByRole("button", { name: "Reject" }));
    expect(await confirm.findByText(/is archived/)).toBeInTheDocument();
    expect(screen.getByText("Round tax once per invoice, not per line")).toBeInTheDocument();
  });

  test("while one verdict runs the other stays focusable but does nothing (aria-disabled, not disabled)", async () => {
    const fetchMock = routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing]),
      [acceptUrl(billing)]: () => new Promise<Response>(() => {}),
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Accept invoices/rounding" }));
    const reject = screen.getByRole("button", { name: "Reject invoices/rounding" });
    await waitFor(() => expect(reject).toHaveAttribute("aria-disabled", "true"));
    expect(reject).not.toHaveAttribute("disabled");
    reject.focus();
    expect(reject).toHaveFocus();
    await userEvent.click(reject);
    expect(fetchMock).not.toHaveBeenCalledWith(expect.stringContaining("/reject"), expect.anything());
  });

  test("both decisions are unavailable while one is running", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing]),
      [acceptUrl(billing)]: () => new Promise<Response>(() => {}),
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Accept invoices/rounding" }));
    const accept = await screen.findByRole("button", { name: "Accept invoices/rounding" });
    await waitFor(() => expect(accept).toHaveAttribute("aria-busy", "true"));
    expect(screen.getByRole("button", { name: "Reject invoices/rounding" })).toHaveAttribute("aria-disabled", "true");
  });

  test("a proposal someone decided first (409 already_decided) leaves with a notice, not an error on the card", async () => {
    let queue = [billing, retries];
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      [acceptUrl(billing)]: () => {
        queue = [retries];
        return json(409, { detail: "#9 was already decided", code: "already_decided" });
      },
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Accept invoices/rounding" }));

    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("#9 was already decided");
    await waitFor(() => expect(screen.queryByText("Round tax once per invoice, not per line")).toBeNull());
    expect(screen.getByText("Back off webhook retries exponentially")).toBeInTheDocument();
    // The notice belongs to the page; no card carries an error for it, and the polite status line does not say it a second time.
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    await userEvent.click(within(notice).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("any other refusal stays on its card and the card stays", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, retries]),
      [acceptUrl(billing)]: () => json(409, { detail: "project 'billing-api' is archived", code: "project_archived" }),
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: "Accept invoices/rounding" }));
    const card = await cardOf("Round tax once per invoice, not per line");
    expect(await card.findByRole("alert")).toHaveTextContent("is archived");
    expect(card.getByRole("button", { name: "Accept invoices/rounding" })).toBeEnabled();
    expect((await cardOf("Back off webhook retries exponentially")).queryByRole("alert")).toBeNull();
  });
});

describe("the ADR preview", () => {
  // The server says whether there is a page to preview; the panel does not work it out.
  const previewable: ReviewItem = { ...billing, adr_preview_available: true };
  const preview = {
    path: "projects/billing-api/adr/ADR-009-rounding.md",
    number: 9,
    template_path: "projects/_templates/adr.md",
    supersedes_kb_ref: "projects/billing-api/adr/ADR-003-rounding.md",
    markdown: "# ADR-009 Round per line\n\nStatus: accepted\n\n- half-even <b>x</b>",
  };

  test("shows the page Accepting would write, as text, and accepts from there", async () => {
    let queue = [previewable];
    const fetchMock = routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, queue),
      "GET /api/projects/billing-api/decisions/9/adr-preview": () => json(200, preview),
      [acceptUrl(billing)]: () => {
        queue = [];
        return json(200, proposal);
      },
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: /Preview the ADR page/ }));
    const dialog = await screen.findByRole("dialog", { name: /ADR page preview · #9/ });
    expect(await within(dialog).findByText(preview.path)).toBeInTheDocument();
    expect(within(dialog).getByText(/the page names ADR-003 as superseded/)).toBeInTheDocument();
    expect(within(dialog).getByText("ADR-009 Round per line")).toBeInTheDocument();
    expect(within(dialog).getByText(/half-even <b>x<\/b>/)).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("button", { name: "Accept #9" }));
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/accept"), expect.anything());
    expect(await screen.findByText("Nothing waits for review")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("a refusal from the preview (KB link off) is shown in it", async () => {
    routeFetch({
      [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [previewable]),
      "GET /api/projects/billing-api/decisions/9/adr-preview": () => json(409, { detail: "the KB link is off" }),
    });
    renderQueue();
    await userEvent.click(await screen.findByRole("button", { name: /Preview the ADR page/ }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("the KB link is off");
  });

  test("a proposal the server marks as having no page to preview has no button", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [{ ...billing, adr_preview_available: false }]) });
    renderQueue();
    await screen.findByText("Round tax once per invoice, not per line");
    await waitFor(() => expect(screen.queryByRole("button", { name: /Preview the ADR page/ })).toBeNull());
  });
});

describe("a phone", () => {
  beforeEach(() => stubViewport(true));

  test("the reason is behind Add a reason, and only a long Why gets Show the whole proposal", async () => {
    // jsdom has no layout: say the first card's text is taller than its three lines.
    const scrollHeight = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.textContent?.includes("Summing exact") ? 200 : 10;
    });
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, retries]) });
    renderQueue();
    const long = await cardOf("Round tax once per invoice, not per line");
    const short = await cardOf("Back off webhook retries exponentially");

    expect(long.queryByLabelText("Reason for invoices/rounding")).toBeNull();
    await userEvent.click(long.getByRole("button", { name: "Add a reason" }));
    expect(long.getByLabelText("Reason for invoices/rounding")).toBeInTheDocument();

    const more = long.getByRole("button", { name: "Show the whole proposal" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(more);
    expect(long.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
    expect(short.queryByRole("button", { name: /whole proposal/ })).toBeNull();
    scrollHeight.mockRestore();
  });

  test("the intro counts the proposals and the fold-out explains a verdict", async () => {
    routeFetch({ [ADRS]: () => json(200, []), "GET /api/ledger/review": () => json(200, [billing, retries]) });
    renderQueue();
    expect(await screen.findByText("2 proposals")).toBeInTheDocument();
    expect(screen.getByText(/wait for you/)).toBeInTheDocument();
    expect(screen.getByText("When you accept")).toBeInTheDocument();
  });
});
