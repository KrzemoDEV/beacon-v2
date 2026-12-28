import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { PullList } from "../api/client";
import { FakeEventSource, json, project, pull, renderWithProviders, routeFetch } from "../test/fakes";
import { stubViewport } from "../test/viewport";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const OPEN = "GET /api/pulls?state=open";

function list(overrides: Partial<PullList> = {}): PullList {
  return {
    github_enabled: true,
    pulls: [pull()],
    more: false,
    counts: [{ project_id: null, open: 1, merged: 0, closed: 0 }],
    checked_at: "2026-11-21T12:00:00Z",
    unreachable: [],
    ...overrides,
  };
}

function open(routes: Record<string, () => Response>, path = "/pulls") {
  const fetchMock = routeFetch({
    "GET /api/projects": () => json(200, [project({ project_id: "p1", slug: "billing" })]),
    ...routes,
  });
  return { fetchMock, ...renderWithProviders(path) };
}

const row = async (name: RegExp) => (await screen.findByRole("link", { name })).closest("li")!;

test("a row says what the pull request is and how its review stands, and opens the review", async () => {
  open({
    [OPEN]: () =>
      json(
        200,
        list({
          pulls: [
            pull({
              project_id: "p1",
              draft: true,
              review: { event: "APPROVE", outdated: true, submitted_at: null },
              reviewed: { state: "done", runs: 1, open_runs: 0, failed_runs: 0, outdated: false, open: 2, high: 1 },
            }),
            pull({ pull_id: "p8", number: 8, title: "Bump a library", author: null }),
          ],
        }),
      ),
  });
  const first = await row(/Handle an empty cart/);
  expect(within(first).getByRole("link")).toHaveAttribute("href", "/pulls/p7");
  expect(first).toHaveTextContent("example/demo #7");
  expect(first).toHaveTextContent("octocat");
  for (const text of ["draft", "billing", "approved · outdated", "1 high finding"]) {
    expect(within(first).getByText(text)).toBeInTheDocument();
  }
  expect(within(await row(/Bump a library/)).getByText("not reviewed")).toBeInTheDocument();
});

test("titles and names from GitHub are shown as text", async () => {
  open({ [OPEN]: () => json(200, list({ pulls: [pull({ title: "<img src=x>\u202Efdp", author: "eve\u202E" })] })) });
  expect(await row(/<img src=x>\\u202efdp/)).toHaveTextContent("eve\\u202e");
  expect(document.querySelector("main img")).toBeNull();
  expect(document.body.innerHTML).not.toContain("\u202E");
});

test("the state and the project are chosen in place and kept in the address", async () => {
  const counts = [
    { project_id: "p1", open: 0, merged: 1, closed: 0 },
    { project_id: null, open: 1, merged: 0, closed: 0 },
  ];
  const { router } = open({
    [OPEN]: () => json(200, list({ counts })),
    "GET /api/pulls?state=merged": () => json(200, list({ counts, pulls: [pull({ title: "Merged one", state: "merged" })] })),
    "GET /api/pulls?state=merged&project_id=p1": () =>
      json(200, list({ counts, pulls: [pull({ title: "Merged in billing", state: "merged", project_id: "p1" })] })),
  });
  await row(/Handle an empty cart/);
  await userEvent.click(screen.getByRole("radio", { name: /Merged/ }));
  await row(/Merged one/);
  await userEvent.click(screen.getByRole("button", { name: /^Project/ }));
  await userEvent.click(await screen.findByRole("option", { name: /billing/ }));
  await row(/Merged in billing/);
  expect(router.state.location.search).toBe("?state=merged&project=billing");
});

test("the repositories that cannot be read are named with the reason", async () => {
  open({
    [OPEN]: () => json(200, list({ unreachable: [{ repo: "github.com/example/secret", project_id: "p1", reason: "the GitHub App is not installed on it" }] })),
  });
  expect(await screen.findByRole("heading", { name: "One repository cannot be read" })).toBeInTheDocument();
  expect(screen.getByText("example/secret").closest("li")).toHaveTextContent("the GitHub App is not installed on it");
});

test("an open pull request out of reach, or of an unknown repository, says it cannot be read", async () => {
  open({
    [OPEN]: () =>
      json(200, list({ pulls: [pull({ readable: false }), pull({ pull_id: "p8", number: 5, title: "Old work", repo: null, url: "", readable: false })] })),
  });
  expect(within(await row(/Handle an empty cart/)).getByText("cannot be read")).toBeInTheDocument();
  const stray = await row(/Old work/);
  expect(stray).toHaveTextContent("unknown repository #5");
  expect(within(stray).queryByText("not reviewed")).not.toBeInTheDocument();
});

test("with GitHub off the page says so instead of looking empty", async () => {
  open({ [OPEN]: () => json(200, list({ github_enabled: false, pulls: [], counts: [], checked_at: null })) });
  expect(await screen.findByRole("heading", { name: "GitHub is off" })).toBeInTheDocument();
});

test("a list that cannot be loaded offers Retry", async () => {
  let calls = 0;
  open({ [OPEN]: () => (++calls === 1 ? json(500, { detail: "down" }) : json(200, list())) });
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load pull requests");
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await row(/Handle an empty cart/)).toBeInTheDocument();
});

test("a pull frame from the stream re-reads the list", async () => {
  let title = "Handle an empty cart";
  open({ [OPEN]: () => json(200, list({ pulls: [pull({ title })] })) });
  await row(/Handle an empty cart/);
  title = "Renamed on GitHub";
  act(() => FakeEventSource.latest().emit("pull", { type: "pull", pull_ids: ["p7"] }));
  expect(await row(/Renamed on GitHub/)).toBeInTheDocument();
});

test("a phone reaches the page from More", async () => {
  stubViewport(true);
  const { router } = open({ [OPEN]: () => json(200, list()) }, "/tasks");
  await userEvent.click(await screen.findByRole("button", { name: "More" }));
  await userEvent.click(within(screen.getByRole("dialog", { name: "More" })).getByRole("link", { name: "Pull requests" }));
  await waitFor(() => expect(router.state.location.pathname).toBe("/pulls"));
  expect(await row(/Handle an empty cart/)).toBeInTheDocument();
});

test("each row shows one CI state; a failed one links to the check, an unread one is unknown", async () => {
  const url = "https://github.com/example/demo/actions/runs/1";
  open({
    [OPEN]: () =>
      json(
        200,
        list({
          pulls: [
            pull({ ci: { state: "failed", blocking: true, check: "backend tests", url } }),
            pull({ pull_id: "p8", number: 8, title: "Bump a library" }),
            pull({ pull_id: "p9", number: 9, title: "No CI here", ci: { state: "none", blocking: false, check: null, url: null } }),
          ],
        }),
      ),
  });
  const failed = await screen.findByRole("link", { name: "CI failed: backend tests" });
  expect(failed).toHaveAttribute("href", url);
  expect(within(await row(/Bump a library/)).getByRole("img", { name: "CI unknown" })).toBeInTheDocument();
  expect(within(await row(/No CI here/)).queryByRole("img", { name: /^CI/ })).not.toBeInTheDocument();
});
