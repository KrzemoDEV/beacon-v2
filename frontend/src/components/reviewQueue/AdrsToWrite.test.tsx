import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi, type Mock } from "vitest";
import type { AdrDraft, AdrDraftView, AdrRequest, AdrRequestListItem } from "../../api/kb";
import { aiStatus, json, routeFetch } from "../../test/fakes";
import { AdrRequestsCard } from "../knowledge/AdrRequestsCard";
import { LONG_TEXT, tldr } from "../../test/tldrFakes";
import { useNavBadges } from "../shell/useNavBadges";
import { AdrsToWrite } from "./AdrsToWrite";

afterEach(() => vi.unstubAllGlobals());

function adrRequest(overrides: Partial<AdrRequest> = {}): AdrRequest {
  return {
    id: 7,
    ledger_seq: 4,
    entry_id: "01JD",
    subject: "db/engine",
    state: "drafted",
    attempts: 0,
    adr_number: null,
    kb_ref: null,
    generator: "model",
    error: null,
    created_at: "2026-12-20T10:00:00Z",
    done_at: null,
    ...overrides,
  };
}

function draft(overrides: Partial<AdrDraft> = {}): AdrDraft {
  return {
    id: 3,
    status: "done",
    model: "orchestrator",
    edited: false,
    repo: "acme/api",
    pull_number: 12,
    head_sha: "abc",
    error: null,
    created_at: "2026-12-20T10:00:00Z",
    finished_at: "2026-12-20T10:01:00Z",
    sources: [{ kind: "pull", ref: "acme/api#12", title: "Switch to Postgres" }],
    content: {
      title: "Use Postgres",
      context: "We need one database.",
      options: [{ name: "Postgres", pros: ["mature"], cons: ["ops"], chosen: true }],
      decision: "Postgres it is.",
      consequences: { positive: ["one engine"], negative: ["migration"] },
      open_questions: [],
      cited_seqs: [4],
      paths: [],
    },
    ...overrides,
  };
}

function view(overrides: Partial<AdrDraftView> = {}): AdrDraftView {
  return { request: adrRequest(), current: draft(), latest: null, stale: false, ...overrides };
}

const LIST = "GET /api/kb/adr-requests?state=awaiting_draft&state=generating&state=drafted";
const DRAFT = "/api/kb/adr-requests/7/draft";

function item(request: AdrRequest, summary = "Use Postgres for everything"): AdrRequestListItem {
  return { request, project_slug: "billing", project_name: "Billing", summary };
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
}

function setup(routes: Record<string, (init?: RequestInit) => Response> = {}, draftView = view()) {
  return routeFetch({
    [LIST]: () => json(200, [item(draftView.request)]),
    [`GET ${DRAFT}`]: () => json(200, draftView),
    "GET /api/ai/status": () => json(200, aiStatus()),
    ...routes,
  });
}

async function openDraft() {
  const user = userEvent.setup();
  render(<AdrsToWrite project={null} />, { wrapper });
  await user.click(await screen.findByRole("button", { name: "Open the draft for db/engine" }));
  return user;
}

const bodyOf = (fetchMock: Mock<(input: string, init?: RequestInit) => Promise<Response>>, key: string) => {
  const call = fetchMock.mock.calls.find(([url, init]) => `${init?.method ?? "GET"} ${url}` === key);
  return call ? JSON.parse(String(call[1]?.body)) : undefined;
};

test("the Review badge counts proposals and ADRs waiting", async () => {
  routeFetch({
    "GET /api/ledger/health": () => json(200, { pending_reviews: 2, adrs_awaiting: 3, default_partition_rows: 0 }),
    "GET /api/sessions": () => json(200, []),
  });
  const { result } = renderHook(() => useNavBadges(), { wrapper });
  await waitFor(() => expect(result.current.badges["/review"]?.count).toBe(5));
  expect(result.current.badges["/review"]?.label).toMatch(/proposals and ADRs/);
});

test("ADRs to write lists the requests with their project, state and error", async () => {
  routeFetch({
    [LIST]: () =>
      json(200, [
        item(adrRequest({ id: 1, subject: "db/engine", state: "awaiting_draft" })),
        item(adrRequest({ id: 2, subject: "api/auth", state: "generating" })),
        item(adrRequest({ id: 3, subject: "ui/theme", state: "drafted", error: "The model timed out" })),
      ]),
  });
  render(<AdrsToWrite project={null} />, { wrapper });
  expect(await screen.findByRole("heading", { name: "ADRs to write" })).toBeInTheDocument();
  const first = screen.getByLabelText("ADR request for db/engine, awaiting draft");
  expect(first).toHaveTextContent("Use Postgres for everything");
  expect(first).toHaveTextContent("#4");
  expect(first).toHaveTextContent("Billing");
  expect(screen.getByLabelText("ADR request for api/auth, generating")).toBeInTheDocument();
  expect(screen.getByLabelText("ADR request for ui/theme, drafted")).toHaveTextContent("The model timed out");
});

test("the model picker marks an OpenRouter model, and Generate sends the one picked", async () => {
  const fetchMock = setup(
    {
      "GET /api/ai/status": () =>
        json(
          200,
          aiStatus({
            models: ["orchestrator", "z-ai/glm-5.3"],
            model_endpoints: { orchestrator: "local", "z-ai/glm-5.3": "openrouter" },
          }),
        ),
      [`POST ${DRAFT}`]: () => json(202, view()),
    },
    view({ request: adrRequest({ state: "awaiting_draft" }), current: null }),
  );
  const user = await openDraft();
  await user.click(await screen.findByRole("button", { name: /^Model/ }));
  await user.click(await screen.findByRole("option", { name: "z-ai/glm-5.3 · OpenRouter" }));
  await user.click(screen.getByRole("button", { name: "Generate" }));
  await waitFor(() => expect(bodyOf(fetchMock, `POST ${DRAFT}`)).toMatchObject({ model: "z-ai/glm-5.3" }));
});

test("Save sends the edited draft with PUT", async () => {
  const fetchMock = setup({ [`PUT ${DRAFT}`]: () => json(200, view()) });
  const user = await openDraft();
  const editor = await screen.findByRole("textbox", { name: /ADR draft/ });
  expect((editor as HTMLTextAreaElement).value).toContain("### Postgres (chosen)\n- Pro: mature\n- Con: ops");
  const text = (editor as HTMLTextAreaElement).value
    .replace("# Use Postgres", "# Adopt Postgres")
    .replace("- Negative: migration", "- Negative: a migration\n- Negative: new backups")
    .replace("### Postgres (chosen)", "### Postgres");
  await user.clear(editor);
  await user.click(editor);
  await user.paste(text);
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(bodyOf(fetchMock, `PUT ${DRAFT}`)).toBeDefined());
  const sent = bodyOf(fetchMock, `PUT ${DRAFT}`);
  expect(sent.title).toBe("Adopt Postgres");
  expect(sent.consequences).toEqual({ positive: ["one engine"], negative: ["a migration", "new backups"] });
  expect(sent.options).toEqual([{ name: "Postgres", pros: ["mature"], cons: ["ops"], chosen: false }]);
  // What Beacon checked stays as it was.
  expect(sent.cited_seqs).toEqual([4]);
});

test("a draft that lost its structure is not saved, and says which line", async () => {
  const fetchMock = setup({ [`PUT ${DRAFT}`]: () => json(200, view()) });
  const user = await openDraft();
  const editor = await screen.findByRole("textbox", { name: /ADR draft/ });
  const text = (editor as HTMLTextAreaElement).value.replace("- Pro: mature", "- mature");
  await user.clear(editor);
  await user.click(editor);
  await user.paste(text);
  expect(await screen.findByText(/start the item with "Pro:" or "Con:"/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(bodyOf(fetchMock, `PUT ${DRAFT}`)).toBeUndefined();
});

test("Publish publishes the draft; Publish from template asks for the template", async () => {
  const fetchMock = setup({ "POST /api/kb/adr-requests/7/publish": () => json(200, adrRequest({ state: "pending" })) });
  const user = await openDraft();
  await user.click(await screen.findByRole("button", { name: "Publish" }));
  await waitFor(() => expect(bodyOf(fetchMock, "POST /api/kb/adr-requests/7/publish")).toEqual({}));
  fetchMock.mockClear();
  await user.click(screen.getByRole("button", { name: "Publish from template" }));
  await waitFor(() =>
    expect(bodyOf(fetchMock, "POST /api/kb/adr-requests/7/publish")).toEqual({ from_template: true }),
  );
});

test("Publish from template is offered before any draft exists", async () => {
  setup({}, view({ request: adrRequest({ state: "awaiting_draft" }), current: null }));
  await openDraft();
  expect(await screen.findByRole("button", { name: "Publish from template" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Generate" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument();
});

test("a regeneration over edits asks first, then resends with replace_edits", async () => {
  let calls = 0;
  const fetchMock = setup({
    [`POST ${DRAFT}`]: () =>
      ++calls === 1 ? json(409, { detail: "edited", code: "adr_edited" }) : json(202, view()),
  });
  const user = await openDraft();
  await user.type(await screen.findByLabelText("PR number or base...head"), "main...feature");
  await user.click(screen.getByRole("button", { name: "Regenerate" }));
  const confirm = await screen.findByRole("button", { name: "Replace my edits" });
  expect(bodyOf(fetchMock, `POST ${DRAFT}`)).toEqual({
    model: "orchestrator",
    compare: "main...feature",
    replace_edits: false,
  });
  fetchMock.mockClear();
  await user.click(confirm);
  await waitFor(() =>
    expect(bodyOf(fetchMock, `POST ${DRAFT}`)).toEqual({
      model: "orchestrator",
      compare: "main...feature",
      replace_edits: true,
    }),
  );
});

test("a stale draft says so, and a failed generation shows its error", async () => {
  setup({}, view({ stale: true, latest: draft({ id: 4, status: "failed", error: "The model refused", content: null }) }));
  await openDraft();
  expect(await screen.findByText("The draft may be out of date")).toBeInTheDocument();
  expect(screen.getByText("The model refused")).toBeInTheDocument();
});

test("the KB card shows the new request states and the generator", () => {
  render(
    <AdrRequestsCard
      browseUrl={null}
      requests={[
        adrRequest({ id: 1, subject: "a", state: "awaiting_draft", generator: null }),
        adrRequest({ id: 2, subject: "b", state: "generating" }),
        adrRequest({ id: 3, subject: "c", state: "drafted", generator: "model" }),
      ]}
    />,
    { wrapper },
  );
  expect(screen.getByLabelText("ADR request for a, awaiting draft")).toBeInTheDocument();
  expect(screen.getByLabelText("ADR request for b, generating")).toBeInTheDocument();
  const drafted = screen.getByLabelText("ADR request for c, drafted");
  expect(within(drafted).getByText(/written by a model/)).toBeInTheDocument();
});

test("a long draft can be summarized, and an unsaved edit is said not to be read", async () => {
  const long = view({ current: draft({ content: { ...draft().content!, context: LONG_TEXT } }) });
  const fetchMock = setup({ "POST /api/tldrs": () => json(200, tldr({ stale: true })), "GET /api/tldrs/td1": () => json(200, tldr({ stale: true })) }, long);
  const user = await openDraft();
  const button = await screen.findByRole("button", { name: "Summarize draft" });
  expect(screen.queryByText(/unsaved edits/)).not.toBeInTheDocument();

  await user.type(screen.getByRole("textbox", { name: "ADR draft" }), " more");
  expect(screen.getByText("Reads the saved draft, not your unsaved edits.")).toBeInTheDocument();

  await user.click(button);
  expect(await screen.findByText(/Summarize again reads the saved draft, not your unsaved edits\./)).toBeInTheDocument();
  expect(bodyOf(fetchMock, "POST /api/tldrs")).toEqual({ kind: "adr_draft", ref: "3" });
});
