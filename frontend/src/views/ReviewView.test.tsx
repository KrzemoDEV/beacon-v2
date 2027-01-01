import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, vi } from "vitest";
import type { CodeReview, Criterion, ReviewComment, ReviewFinding, ReviewPage, ReviewRun } from "../api/client";
import { LONG_TEXT, tldr } from "../test/tldrFakes";
import { stubViewport } from "../test/viewport";
import { FakeEventSource, aiStatus, json, pull, renderWithProviders, routeFetch, task } from "../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

const PATCH = "@@ -1,3 +1,4 @@\n line one\n-old two\n+new two\n+new three\n line four";
const HEAD = "abcdef1234567";
/** The pull request of the task t1. */
const PR = pull({ task_id: "t1", head_sha: HEAD, head_branch: "beacon/t1" });

function comment(overrides: Partial<ReviewComment> = {}): ReviewComment {
  return {
    comment_id: "c1",
    commit_sha: HEAD,
    path: "src/app.py",
    line: 2,
    side: "RIGHT",
    body: "Why not a constant?",
    author_kind: "human",
    state: "draft",
    review_id: null,
    created_at: "2026-11-21T12:00:00Z",
    updated_at: "2026-11-21T12:00:00Z",
    submitted_at: null,
    outdated: false,
    ...overrides,
  };
}

function run(overrides: Partial<ReviewRun> = {}): ReviewRun {
  return {
    run_id: "run-1",
    commit_sha: HEAD,
    base_branch: "main",
    model: "anthropic/reviewer",
    brief: "with",
    status: "done",
    replaced: false,
    waits_for: null,
    machine: "studio",
    error: null,
    seconds: 412,
    cost_usd: 0.84,
    tokens: { input: 90_000, output: 10_000 },
    tool_calls: 57,
    blocked_calls: 0,
    created_at: "2026-11-21T12:00:00Z",
    started_at: "2026-11-21T12:00:00Z",
    finished_at: "2026-11-21T12:05:00Z",
    ...overrides,
  };
}

function finding(overrides: Partial<ReviewFinding> = {}): ReviewFinding {
  return {
    finding_id: "f1",
    run_id: "run-1",
    severity: "high",
    title: "Wrong total",
    file: "src/app.py",
    line: 2,
    failure: "Two items: the total is the last price.",
    state: "open",
    reason: null,
    dismissed_at: null,
    review_id: null,
    ...overrides,
  };
}

const START = { available: true, reason: null, waits_for: null };
/** What the activity route answers for `current`. */
const activityOf = ({ comments, reviews, runs, findings, findings_outdated, brief, start }: ReviewPage) => ({
  comments,
  reviews,
  runs,
  findings,
  findings_outdated,
  brief,
  start,
});

function reviewRecord(overrides: Partial<CodeReview> = {}): CodeReview {
  return {
    review_id: "r1",
    commit_sha: HEAD,
    event: "COMMENT",
    body: null,
    state: "submitted",
    github_review_id: 1,
    github_url: "https://github.com/example/demo/pull/7#pullrequestreview-1",
    error: null,
    created_at: "2026-11-21T12:00:00Z",
    submitted_at: "2026-11-21T12:00:00Z",
    ...overrides,
  };
}

function page(overrides: Partial<ReviewPage> = {}): ReviewPage {
  return {
    pr: PR,
    files: [
      {
        path: "src/app.py",
        previous_path: null,
        status: "modified",
        additions: 2,
        deletions: 1,
        patch: PATCH,
        no_patch: null,
        // Line 1 and old line 3 are unchanged: GitHub would refuse a comment on them.
        commentable: { LEFT: [2], RIGHT: [2, 3] },
      },
      {
        path: "logo.png",
        previous_path: null,
        status: "added",
        additions: 0,
        deletions: 0,
        patch: null,
        no_patch: "binary",
        commentable: { LEFT: [], RIGHT: [] },
      },
    ],
    files_cut: false,
    ci: { state: "none", blocking: false, checks: [], unread: [] },
    comments: [],
    reviews: [],
    runs: [],
    consult_session_id: "s9",
    findings: [],
    findings_outdated: false,
    brief: null,
    start: START,
    merge: { available: false, reason: "approve the pull request in Beacon first" },
    ...overrides,
  };
}

function criterion(overrides: Partial<Criterion> = {}): Criterion {
  return { n: 1, text: "Exports respect the filters", text_sha: "sha1", session_checked_at: null, owner_checked_at: null, ...overrides };
}

type Calls = ReturnType<typeof routeFetch>;

function bodyOf(fetchMock: Calls, method: string, url: string): unknown {
  const call = fetchMock.mock.calls.find(([u, init]) => u === url && (init?.method ?? "GET") === method);
  return call && JSON.parse(String(call[1]?.body));
}

const sent = (fetchMock: Calls, method: string, url: string) =>
  fetchMock.mock.calls.some(([u, init]) => u === url && (init?.method ?? "GET") === method);

function open(
  routes: Record<string, () => Response> = {},
  current: ReviewPage = page(),
  path = "/pulls/p7",
  taskOverrides = {},
) {
  const fetchMock = routeFetch({
    "GET /api/tasks/t1": () => json(200, task({ title: "Fix the flaky test", ...taskOverrides })),
    "GET /api/pulls/p7/review": () => json(200, current),
    ...routes,
  });
  const view = renderWithProviders(path);
  return { fetchMock, ...view };
}

describe("the head card", () => {
  test("names the task, the repository, the pull request and the branch facts", async () => {
    open({}, page(), "/pulls/p7", { status: "review", machine: "build-box" });
    expect(await screen.findByRole("heading", { level: 1, name: /Fix the flaky test\s+demo/ })).toBeInTheDocument();
    expect(screen.getByText("PR #7 · open")).toBeInTheDocument();
    expect(screen.getByText("main ← beacon/t1")).toBeInTheDocument();
    expect(screen.getByText("head abcdef1")).toBeInTheDocument();
    expect(screen.getByText("build-box · s9")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Fix the flaky test" })).toHaveAttribute("href", "/tasks/t1");
  });

  test("opens the pull request on GitHub only through a safe link", async () => {
    open({}, page({ pr: { ...PR, url: "javascript:alert(1)" } }));
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("link", { name: "Open on GitHub" })).not.toBeInTheDocument();
  });

  test("a phone names the way back by the task's id", async () => {
    stubViewport(true);
    open();
    expect(await screen.findByRole("link", { name: "Back to Task t1" })).toBeInTheDocument();
  });
});

describe("loading and refusals", () => {
  test("shows a loading state until the page arrives", async () => {
    open({ "GET /api/pulls/p7/review": () => new Promise<Response>(() => undefined) as unknown as Response });
    expect(await screen.findByText("Loading the pull request")).toBeInTheDocument();
  });

  test("a pull request that does not exist says so, with the way to the list, and offers no Retry", async () => {
    open({ "GET /api/pulls/p7/review": () => json(404, { detail: "no pull request 'p7'" }) });
    expect(await screen.findByText("No such pull request")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the list" })).toHaveAttribute("href", "/pulls");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  test("a review that was open when its task was deleted goes on without the task", async () => {
    let deleted = false;
    open({
      "GET /api/pulls/p7/review": () => json(200, deleted ? page({ pr: { ...PR, task_id: null }, consult_session_id: null }) : page()),
      "GET /api/tasks/t1": () => (deleted ? json(404, { detail: "no task 't1'" }) : json(200, task({ title: "Fix the flaky test" }))),
    });
    await screen.findByRole("heading", { level: 1, name: /Fix the flaky test/ });

    deleted = true;
    act(() => FakeEventSource.latest().emit("task", { type: "task", task_id: "t1" }));

    expect(await screen.findByRole("heading", { level: 1, name: /Handle an empty cart/ })).toBeInTheDocument();
    expect(screen.queryByText("Could not refresh the review")).not.toBeInTheDocument();
  });

  test("GitHub being off is named by its code", async () => {
    open({ "GET /api/pulls/p7/review": () => json(409, { detail: "GitHub is off", code: "github_off" }) });
    expect(await screen.findByRole("heading", { name: "GitHub is off" })).toBeInTheDocument();
  });

  test("a GitHub failure is an error with Retry, not a thrown page", async () => {
    let calls = 0;
    open({
      "GET /api/pulls/p7/review": () => {
        calls += 1;
        return calls === 1 ? json(502, { detail: "GitHub did not answer" }) : json(200, page());
      },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the review");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
  });
});

describe("a pull request without a task", () => {
  const byHand = () => page({ pr: pull(), consult_session_id: null });

  test("is named by its own title and author, and the way back is the list", async () => {
    const { fetchMock } = open({}, byHand());
    expect(await screen.findByRole("heading", { level: 1, name: /Handle an empty cart\s+demo/ })).toBeInTheDocument();
    expect(screen.getByText("octocat")).toBeInTheDocument();
    expect(screen.getByText("main ← fix/empty-cart")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Pull requests" })).toHaveAttribute("href", "/pulls");
    expect(fetchMock.mock.calls.some(([url]) => url.startsWith("/api/tasks/t"))).toBe(false);
  });

  test("offers nobody to ask, and everything else", async () => {
    open({}, byHand(), "/pulls/p7?tab=files");
    await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(screen.queryByRole("button", { name: /Ask the agent/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit review" })).toBeInTheDocument();
  });

  test("a draft from a fork says both, and hostile names stay text", async () => {
    open({}, page({ pr: pull({ draft: true, from_fork: true, title: "<b>x</b>\u202Etxt", head_branch: "a\u202Eb" }) }));
    expect(await screen.findByRole("heading", { level: 1, name: /<b>x<\/b>\\u202etxt/ })).toBeInTheDocument();
    expect(screen.getByText("draft")).toBeInTheDocument();
    expect(screen.getByText("from a fork")).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("\u202E");
  });
});

describe("what it must do", () => {
  const brief: ReviewPage["brief"] = {
    status: "done",
    error: null,
    content: {
      goal: "An empty cart costs nothing.",
      criteria: ["The total of no items is 0"],
      guessed: true,
      rules: [{ file: "CLAUDE.md", quote: "Money is counted in cents." }],
      questions: ["What does the invoice job do with a total of 0?"],
    },
  };

  test("without a task the goal and its criteria are the brief's, and marked as guessed", async () => {
    open({}, page({ pr: pull(), brief }));
    const card = within(await screen.findByRole("region", { name: "What it must do" }));
    expect(card.getByText("An empty cart costs nothing.")).toBeInTheDocument();
    expect(card.getByText(/^Guessed from the description/)).toBeInTheDocument();
    expect(card.getByText("1 criterion")).toBeInTheDocument();
    expect(card.getByText("The total of no items is 0")).toBeInTheDocument();
    // Nothing to tick: nobody set them.
    expect(card.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(card.getByText("Money is counted in cents.")).toBeInTheDocument();
  });

  test("a phone folds guessed criteria: there is nothing to tick in them", async () => {
    stubViewport(true);
    open({}, page({ pr: pull(), brief }));
    const fold = await screen.findByText("1 criterion, guessed");
    expect(screen.getByText("An empty cart costs nothing.")).toBeVisible();
    expect(screen.getByText("The total of no items is 0")).not.toBeVisible();
    await userEvent.click(fold);
    expect(screen.getByText("The total of no items is 0")).toBeVisible();
  });

  test("a brief that failed says the reviewer goes without one, and leaves no empty card", async () => {
    open({}, page({ pr: pull(), brief: { status: "failed", content: null, error: "the model did not answer in time" } }));
    expect(await screen.findByText(/goes without a brief\. The model did not answer in time\./)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "What it must do" })).not.toBeInTheDocument();
  });

  test("a brief being written says so", async () => {
    open({}, page({ pr: pull(), brief: { status: "open", content: null, error: null } }));
    const card = within(await screen.findByRole("region", { name: "What it must do" }));
    expect(card.getByText("The goal is being written…")).toBeInTheDocument();
  });

  test("before a review, and without a task, there is nothing to say about it", async () => {
    open({}, page({ pr: pull() }));
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "What it must do" })).not.toBeInTheDocument();
  });
});

describe("the reviews", () => {
  const findings = () => within(screen.getByRole("group", { name: "Findings" }));

  test("three reviews are listed with what each knew, and their findings together", async () => {
    open(
      {},
      page({
        // Newest first, as the server lists them.
        runs: [
          run({ run_id: "run-3", model: "openrouter/deep/second", brief: "without", status: "failed", error: "usage limit reached" }),
          run({ run_id: "run-2", brief: "without" }),
          run(),
        ],
        findings: [finding(), finding({ finding_id: "f2", run_id: "run-2", severity: "medium", title: "Unused result", file: "src/other.py", line: 9 })],
      }),
    );
    expect(await screen.findByRole("heading", { name: "1 of 3 reviews failed · 1 high finding open" })).toBeInTheDocument();
    const lines = within(screen.getByRole("list", { name: "Reviews of these changes" })).getAllByRole("listitem");
    expect(lines.map((line) => line.textContent)).toEqual([
      "reviewer · knows the goal · 1 finding in 6 min",
      "reviewer · without the goal · 1 finding in 6 min",
      "second · without the goal · failed: usage limit reached",
    ]);
    expect(screen.getByText(/There may be more: the failed ones saw nothing\./)).toBeInTheDocument();
    const cards = findings().getAllByRole("article");
    expect(cards.map((card) => card.getAttribute("aria-label"))).toEqual(["high finding: Wrong total", "medium finding: Unused result"]);
    expect(within(cards[0]).getByText("Two items: the total is the last price.")).toBeInTheDocument();
    expect(cards[0]).toHaveTextContent("found by reviewer");
  });

  test("a finding opens its line in the diff, or the file on GitHub when the diff does not show it", async () => {
    const { router } = open({}, page({ runs: [run()], findings: [finding(), finding({ finding_id: "f2", file: "src/other.py", line: 9 })] }));
    expect(await screen.findByRole("link", { name: "src/other.py:9 on GitHub" })).toHaveAttribute(
      "href",
      `https://github.com/example/demo/blob/${HEAD}/src/other.py#L9`,
    );
    await userEvent.click(screen.getByRole("button", { name: "src/app.py:2 in the diff" }));
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(within(diff).getByRole("article", { name: "high finding: Wrong total" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?tab=files&file=src%2Fapp.py&line=RIGHT%3A2");
    expect(within(screen.getByRole("navigation", { name: "Changed files" })).getByText("1 finding")).toBeInTheDocument();
  });

  test("the same finding brings its line back into view on every click", async () => {
    const scrolled = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrolled;
    try {
      open({}, page({ runs: [run()], findings: [finding()] }));
      const place = await screen.findByRole("button", { name: "src/app.py:2 in the diff" });
      await userEvent.click(place);
      await userEvent.click(place);
      expect(scrolled).toHaveBeenCalledTimes(2);
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
    }
  });

  test("a model's words stay text", async () => {
    open({}, page({ runs: [run()], findings: [finding({ title: "<b>x</b>\u202Etxt", failure: "See [the guide](https://evil.example/x) <img src=x>" })] }));
    await screen.findByRole("group", { name: "Findings" });
    const card = findings().getByRole("article", { name: /high finding/ });
    expect(within(card).getByRole("heading", { name: "<b>x</b>\\u202etxt" })).toBeInTheDocument();
    expect(card.querySelector("img, a")).toBeNull();
  });

  test("a high finding is dismissed with a reason only, and can be reopened", async () => {
    let current = finding();
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () => json(200, page({ runs: [run()], findings: [current] })),
      "POST /api/pulls/p7/review/findings/f1/dismiss": () => {
        current = finding({ state: "dismissed", reason: "The caller never sends two." });
        return json(200, current);
      },
      "POST /api/pulls/p7/review/findings/f1/reopen": () => {
        current = finding();
        return json(200, current);
      },
    }, page(), "/pulls/p7?tab=comments");
    await userEvent.click(await screen.findByRole("button", { name: "Dismiss Wrong total" }));
    const why = screen.getByRole("textbox", { name: "Why it does not hold, or is accepted" });
    expect(why).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Dismiss: Wrong total" }));
    expect(sent(fetchMock, "POST", "/api/pulls/p7/review/findings/f1/dismiss")).toBe(false);
    await userEvent.type(why, "The caller never sends two.");
    await userEvent.click(screen.getByRole("button", { name: "Dismiss: Wrong total" }));

    expect(await screen.findByRole("heading", { name: "No findings left" })).toBeInTheDocument();
    expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/findings/f1/dismiss")).toEqual({ reason: "The caller never sends two." });
    await userEvent.click(screen.getByText("1 dismissed"));
    expect(screen.getByText("The caller never sends two.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reopen Wrong total" }));
    expect(await screen.findByRole("heading", { name: "1 high finding open" })).toBeInTheDocument();
  });

  test("findings of older code are shown as such, with nothing to send", async () => {
    open({}, page({ runs: [run({ status: "superseded", commit_sha: "1111111aaaa" })], findings: [finding()], findings_outdated: true }));
    expect(await screen.findByRole("heading", { name: "Outdated" })).toBeInTheDocument();
    expect(screen.getByText(/^The review read 1111111; the pull request is at abcdef1 now\. Review it again/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review again" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Comment" })).toBeChecked();
  });

  test("while the newest commits are being read, the older findings say what they are of", async () => {
    open(
      {},
      page({
        runs: [
          run({ run_id: "run-2", status: "running", seconds: null, finished_at: null }),
          run({ status: "superseded", commit_sha: "1111111aaaa" }),
        ],
        findings: [finding()],
        findings_outdated: true,
      }),
    );
    expect(await screen.findByRole("heading", { name: "Reviewing" })).toBeInTheDocument();
    expect(screen.getByText(/^The findings here are of an earlier review\. The review read 1111111; the pull request is at abcdef1 now\./)).toBeInTheDocument();
  });

  test("three reviews say how many have ended while the rest read", async () => {
    open(
      {},
      page({
        runs: [
          run({ run_id: "run-3", status: "running", brief: "without", seconds: null, finished_at: null }),
          run({ run_id: "run-2", status: "running", brief: "without", seconds: null, finished_at: null }),
          run(),
        ],
      }),
    );
    expect(await screen.findByText(/^1 of 3 ended\./)).toBeInTheDocument();
  });

  test("a review against another base branch is none of the present changes", async () => {
    open({}, page({ runs: [run({ status: "superseded", base_branch: "release" })], findings: [finding()], findings_outdated: true }));
    expect(await screen.findByRole("heading", { name: "Outdated" })).toBeInTheDocument();
    expect(screen.getByText(/^The review read the changes against release; the pull request goes into main now/)).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Reviews of these changes" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: /^Comments/ }));
    expect(within(screen.getByRole("region", { name: "Review runs" })).getByText(/on abcdef1 against release/)).toBeInTheDocument();
  });

  test("a waiting review says what it waits for", async () => {
    open({}, page({ runs: [run({ status: "queued", waits_for: "no connected machine runs reviews", machine: null, seconds: null, finished_at: null })] }));
    expect(await screen.findByRole("heading", { name: "Waiting for a machine" })).toBeInTheDocument();
    expect(screen.getByText(/^No connected machine runs reviews\./)).toBeInTheDocument();
  });

  test("both kinds of review can be started", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/runs": () => json(202, [run({ status: "queued" })]) });
    expect(await screen.findByRole("heading", { name: "Not reviewed yet" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Three reviews" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/runs")).toEqual({ kind: "full" }));
    expect(screen.getByRole("button", { name: "Review" })).toBeInTheDocument();
  });

  test("a review that cannot start says why, before a click", async () => {
    const { fetchMock } = open({}, page({ start: { available: false, reason: "the machine agents are off", waits_for: null } }));
    const button = await screen.findByRole("button", { name: "Review" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveAccessibleDescription("The machine agents are off.");
    await userEvent.click(button);
    expect(sent(fetchMock, "POST", "/api/pulls/p7/review/runs")).toBe(false);
  });

  test("a start another tab won re-reads the page; another failure is shown at the button", async () => {
    let answer = () => json(500, { detail: "The database is down" });
    let start: ReviewPage["start"] = START;
    open({
      "GET /api/pulls/p7/review": () => json(200, page({ start })),
      "POST /api/pulls/p7/review/runs": () => answer(),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Review" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The database is down");
    answer = () => {
      start = { available: false, reason: "a review of it is open", waits_for: null };
      return json(409, { detail: "refused for another reason", code: "run_open" });
    };
    await userEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(await screen.findByText("A review of it is open.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("every run stays in the list, with what it took", async () => {
    open({}, page({ runs: [run({ blocked_calls: 2 }), run({ run_id: "old", brief: null, model: "file-reader", seconds: null, cost_usd: null, tokens: null, tool_calls: null, blocked_calls: null, machine: null })] }), "/pulls/p7?tab=comments");
    const runs = within(await screen.findByRole("region", { name: "Review runs" }));
    expect(runs.getByText(/on abcdef1 · studio · 6 min · .*0\.84.* · 57 tool calls · 2 refused by the guard · 100k tokens/i)).toBeInTheDocument();
    expect(runs.getByText("file-reader")).toBeInTheDocument();
  });
});

describe("the comments", () => {
  const first = comment({ body: "Use a **constant** here, see [the guide](https://evil.example/x) and `FOO`. <img src=x>" });

  test("each comment names its author as a word, shows its code verbatim and never builds a link from its text", async () => {
    open(
      {},
      page({
        reviews: [reviewRecord({ review_id: "r1", event: "REQUEST_CHANGES" })],
        comments: [
          first,
          // From when a model drafted comments.
          comment({ comment_id: "model", line: 3, body: "Theirs.", author_kind: "reviewer_model", state: "submitted", review_id: "r1" }),
          comment({ comment_id: "old", line: 3, body: "Old one.", outdated: true, commit_sha: "9999999zzz" }),
          comment({ comment_id: "sent", line: 3, body: "Sent one.", state: "submitted", review_id: "r1" }),
        ],
      }),
    );
    const article = await screen.findByRole("article", { name: "you comment on src/app.py, line 2" });
    expect(article.querySelector("img")).toBeNull();
    // A markdown link keeps its words and loses its target.
    expect(within(article).getByText(/the guide/)).toBeInTheDocument();
    expect(article.querySelector("a")).toBeNull();
    expect(within(article).getByText("constant").tagName).toBe("STRONG");

    expect(screen.getAllByRole("article", { name: "you comment on src/app.py, line 3" })).toHaveLength(2);
    expect(screen.getByText("review model · submitted")).toBeInTheDocument();
    expect(screen.getByText("you · outdated")).toBeInTheDocument();
    expect(screen.getAllByText(/never sent/).length).toBeGreaterThan(0);
    expect(screen.getByText("you · submitted")).toBeInTheDocument();
    expect(screen.getAllByText(/in request changes/)).toHaveLength(2);
    expect(screen.getAllByRole("link", { name: "Open on GitHub" }).some((a) => a.getAttribute("href")?.includes("pullrequestreview-1"))).toBe(true);
  });

  test("the code a comment points at is the diff's lines, and scrolls inside a box the keyboard reaches", async () => {
    open({}, page({ comments: [comment({ line: 3 })] }));
    const box = await screen.findByRole("region", { name: "Code at src/app.py, line 3" });
    expect(box).toHaveAttribute("tabindex", "0");
    expect(within(box).getByText("new two")).toBeInTheDocument();
    expect(within(box).getByText("new three")).toBeInTheDocument();
  });

  test("without comments the page opens on the code, and a comment drafted there does not move it", async () => {
    let comments: ReviewComment[] = [];
    open({
      "GET /api/pulls/p7/review": () => json(200, page({ comments })),
      "POST /api/pulls/p7/review/comments": () => {
        comments = [comment()];
        return json(201, comments[0]);
      },
    });
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(screen.getByRole("link", { name: /^Files changed/ })).toHaveAttribute("aria-current", "page");
    await userEvent.click(within(diff).getByRole("button", { name: "Comment on line 2" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Your comment on line 2" }), "Why not a constant?");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await within(diff).findByText("Why not a constant?")).toBeInTheDocument();
  });

  test("with comments the page opens on them", async () => {
    open({}, page({ comments: [comment()] }));
    expect(await screen.findByRole("region", { name: "Comments" })).toBeInTheDocument();
  });

  test("an empty list says so and leads to the files", async () => {
    open({}, page(), "/pulls/p7?tab=comments");
    expect(await screen.findByText("No comments on this pull request.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open files changed" }));
    expect(await screen.findByRole("region", { name: "Diff of src/app.py" })).toBeInTheDocument();
  });

  test("the filter lives in the address and keeps only what it names", async () => {
    const { router } = open({}, page({ comments: [comment(), comment({ comment_id: "old", line: 3, body: "Old one.", outdated: true })] }));
    expect(await screen.findByText("Old one.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: /^Drafts/ }));
    expect(router.state.location.search).toBe("?show=drafts");
    expect(screen.queryByText("Old one.")).not.toBeInTheDocument();
    expect(screen.getByText("Why not a constant?")).toBeInTheDocument();
  });

  test("a filter nothing matches says so and shows everything again", async () => {
    open({}, page({ comments: [comment()] }), "/pulls/p7?show=outdated");
    expect(await screen.findByText("No outdated comments.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(await screen.findByText("Why not a constant?")).toBeInTheDocument();
  });

  test("a phone starts on the drafts and keeps the older comments behind one line", async () => {
    stubViewport(true);
    open({}, page({ comments: [comment(), comment({ comment_id: "sent", line: 3, body: "Sent one.", state: "submitted" })] }));
    expect(await screen.findByRole("radio", { name: /^Drafts/ })).toBeChecked();
    expect(screen.getByText("Why not a constant?")).toBeVisible();
    expect(screen.getByText("Sent one.")).not.toBeVisible();
    expect(screen.getByText("Submitted and outdated")).toBeInTheDocument();
  });

  test("a draft is edited in place and the page is read again", async () => {
    const edited = comment({ body: "Better words." });
    let current = [comment()];
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () => json(200, page({ comments: current })),
      "PATCH /api/pulls/p7/review/comments/c1": () => {
        current = [edited];
        return json(200, edited);
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Edit draft on src/app.py, line 2" }));
    const field = screen.getByRole("textbox", { name: "Edit comment on src/app.py, line 2" });
    expect(field).toHaveFocus();
    await userEvent.clear(field);
    await userEvent.type(field, "Better words.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Better words.")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "PATCH", "/api/pulls/p7/review/comments/c1")).toEqual({ body: "Better words." });
    // The form is gone: the focus is back on the button that opened it.
    await waitFor(() => expect(screen.getByRole("button", { name: "Edit draft on src/app.py, line 2" })).toHaveFocus());
  });

  test("a discarded draft goes and the focus rests on the list", async () => {
    let current = [comment()];
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () => json(200, page({ comments: current })),
      "DELETE /api/pulls/p7/review/comments/c1": () => {
        current = [];
        return json(204, null);
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Discard draft on src/app.py, line 2" }));
    await waitFor(() => expect(sent(fetchMock, "DELETE", "/api/pulls/p7/review/comments/c1")).toBe(true));
    expect(await screen.findByText("No comments on this pull request.")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Comments" })).toHaveFocus();
  });

  test("a failed discard shows the reason and keeps the draft", async () => {
    open({ "DELETE /api/pulls/p7/review/comments/c1": () => json(404, { detail: "no such comment" }) }, page({ comments: [comment()] }));
    await userEvent.click(await screen.findByRole("button", { name: "Discard draft on src/app.py, line 2" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no such comment");
    expect(screen.getByText("Why not a constant?")).toBeInTheDocument();
  });
});

describe("Files changed", () => {
  const files = "/pulls/p7?tab=files";

  test("shows the diff as text with both numbers, and only the lines GitHub accepts get a comment button", async () => {
    open({}, page(), files);
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(within(diff).getByText("new two")).toBeInTheDocument();
    expect(within(diff).getByText("old two")).toBeInTheDocument();
    expect(within(diff).getByRole("button", { name: "Comment on line 2" })).toBeInTheDocument();
    expect(within(diff).getByRole("button", { name: "Comment on old line 2" })).toBeInTheDocument();
    // Line 1 is unchanged and GitHub would refuse a comment there.
    expect(within(diff).queryByRole("button", { name: "Comment on line 1" })).not.toBeInTheDocument();
    expect(diff).toHaveAttribute("tabindex", "0");
  });

  test("saving a draft posts the line and the side and puts the focus back on the line's button", async () => {
    let current: ReviewComment[] = [];
    const saved = comment({ comment_id: "new", body: "Name this." });
    const { fetchMock } = open(
      {
        "GET /api/pulls/p7/review": () => json(200, page({ comments: current })),
        "POST /api/pulls/p7/review/comments": () => {
          current = [saved];
          return json(201, saved);
        },
      },
      page(),
      files,
    );
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    await userEvent.click(within(diff).getByRole("button", { name: "Comment on line 2" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Your comment on line 2" }), "Name this.");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByText("Name this.")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/comments")).toEqual({
      path: "src/app.py",
      line: 2,
      side: "RIGHT",
      body: "Name this.",
    });
    await waitFor(() => expect(within(diff).getByRole("button", { name: "Comment on line 2" })).toHaveFocus());
  });

  test("a removed line is commented on the LEFT side", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/comments": () => json(201, comment()) }, page(), files);
    await userEvent.click(await screen.findByRole("button", { name: "Comment on old line 2" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Your comment on old line 2" }), "Why remove it?");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/comments")).toMatchObject({ line: 2, side: "LEFT" }));
  });

  test("a draft is not saved empty, and a refusal is shown with the text kept", async () => {
    open({ "POST /api/pulls/p7/review/comments": () => json(422, { detail: "GitHub refuses this line" }) }, page(), files);
    await userEvent.click(await screen.findByRole("button", { name: "Comment on line 2" }));
    expect(screen.getByRole("button", { name: "Save draft" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.type(screen.getByRole("textbox", { name: "Your comment on line 2" }), "Hmm");
    await userEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub refuses this line");
    expect(screen.getByRole("textbox", { name: "Your comment on line 2" })).toHaveValue("Hmm");
  });

  test("comments sit under their lines; the list counts what waits on each file", async () => {
    open({}, page({ runs: [run()], findings: [finding({ line: 90 })], comments: [comment({ line: 3, body: "Mine." })] }), files);
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(within(diff).getByText("Mine.")).toBeInTheDocument();
    const list = within(screen.getByRole("navigation", { name: "Changed files" }));
    expect(list.getByText("1 finding")).toBeInTheDocument();
    expect(list.getByText("1 draft")).toBeInTheDocument();
    // The diff does not show line 90: the finding is above it, not lost.
    expect(within(diff).queryByRole("article", { name: /Wrong total/ })).not.toBeInTheDocument();
    const pane = within(screen.getByRole("region", { name: "Changes in src/app.py" }));
    expect(pane.getByRole("heading", { name: "In this file, outside the diff" })).toBeInTheDocument();
    expect(pane.getByRole("article", { name: /Wrong total/ })).toBeInTheDocument();
  });

  test("a file without a patch says why and links to the files on GitHub", async () => {
    open({}, page(), `${files}&file=logo.png`);
    expect(await screen.findByText("Binary file.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /Diff of/ })).not.toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Changes in logo.png" })).getByRole("link", { name: "Open on GitHub" })).toHaveAttribute(
      "href",
      "https://github.com/example/demo/pull/7/files",
    );
  });

  test("a diff too large for GitHub says so", async () => {
    const big = page();
    big.files[1] = { ...big.files[1], no_patch: "too_large", additions: 5000 };
    open({}, big, `${files}&file=logo.png`);
    expect(await screen.findByText("Diff too large.")).toBeInTheDocument();
  });

  test("choosing another file keeps the page in the address; Next goes on", async () => {
    const { router } = open({}, page(), files);
    await userEvent.click(await screen.findByRole("button", { name: /logo\.png/ }));
    expect(router.state.location.search).toBe("?tab=files&file=logo.png");
    expect(screen.getByRole("button", { name: "Next file" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(screen.getByRole("button", { name: "Previous file" }));
    expect(await screen.findByRole("region", { name: "Diff of src/app.py" })).toBeInTheDocument();
  });

  test("a phone chooses the file in a sheet", async () => {
    stubViewport(true);
    open({}, page(), files);
    await userEvent.click(await screen.findByRole("button", { name: /Change file/ }));
    await userEvent.click(within(screen.getByRole("dialog", { name: "Changed files" })).getByRole("button", { name: /logo\.png/ }));
    expect(await screen.findByText("Binary file.")).toBeInTheDocument();
  });

  test("a pull request with more files than are listed says to read the rest on GitHub", async () => {
    open({}, page({ files_cut: true }), files);
    expect(await screen.findByText(/more files than are listed here/)).toBeInTheDocument();
  });
});

describe("the verdict", () => {
  const form = () => within(screen.getByRole("form", { name: "Your verdict" }));

  test("submit posts the event and the body, and clears the body", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/submit": () => json(201, reviewRecord()) }, page({ comments: [comment()] }));
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.click(form().getByRole("radio", { name: "Request changes" }));
    await userEvent.type(form().getByRole("textbox", { name: "Review body" }), "Please fix.");
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/submit")).toEqual({ event: "REQUEST_CHANGES", head_sha: HEAD, base_branch: "main", body: "Please fix.", finding_ids: [] }));
    await waitFor(() => expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue(""));
  });

  test("the bar says what goes with it and what stays behind", async () => {
    open({}, page({ comments: [comment(), comment({ comment_id: "two", line: 3 }), comment({ comment_id: "old", outdated: true, commit_sha: "9999999zzz" })] }));
    expect(await screen.findByText("2 drafts go with it · 1 outdated stays behind")).toBeInTheDocument();
  });

  const three = [
    finding(),
    finding({ finding_id: "f2", severity: "medium", title: "Unused result" }),
    finding({ finding_id: "f3", severity: "low", title: "Odd name" }),
  ];

  test("an open high finding suggests a request for changes, which takes the ticked findings along", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/submit": () => json(201, reviewRecord()) }, page({ runs: [run()], findings: three }));
    await screen.findByRole("form", { name: "Your verdict" });
    expect(form().getByRole("radio", { name: "Request changes" })).toBeChecked();
    // A low one stays unless it is ticked.
    expect(form().getByText("2 findings go with it")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Send to the author: Unused result" }));
    await userEvent.click(screen.getByText("1 low"));
    await userEvent.click(screen.getByRole("checkbox", { name: "Send to the author: Odd name" }));
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    await waitFor(() =>
      expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/submit")).toEqual({
        event: "REQUEST_CHANGES",
        head_sha: HEAD,
        base_branch: "main",
        body: null,
        finding_ids: ["f1", "f3"],
      }),
    );
  });

  test("an approval waits while a high finding is open, and takes no findings", async () => {
    const { fetchMock } = open({}, page({ runs: [run()], findings: three }));
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.click(form().getByRole("radio", { name: "Approve" }));
    expect(screen.queryByRole("checkbox", { name: /Send to the author/ })).not.toBeInTheDocument();
    const submit = form().getByRole("button", { name: "Submit review" });
    expect(submit).toHaveAccessibleDescription(/1 high finding open: dismiss it with a reason, or request changes/);
    await userEvent.click(submit);
    expect(sent(fetchMock, "POST", "/api/pulls/p7/review/submit")).toBe(false);
  });

  test("a comment with nothing to say cannot be sent; an approval may be empty", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/submit": () => json(201, reviewRecord({ event: "APPROVE" })) });
    await screen.findByRole("form", { name: "Your verdict" });
    const submit = form().getByRole("button", { name: "Submit review" });
    expect(submit).toHaveAttribute("aria-disabled", "true");
    expect(submit).toHaveAccessibleDescription(/Write a line first, or draft a comment/);
    await userEvent.click(submit);
    expect(sent(fetchMock, "POST", "/api/pulls/p7/review/submit")).toBe(false);
    await userEvent.click(form().getByRole("radio", { name: "Approve" }));
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/submit")).toEqual({ event: "APPROVE", head_sha: HEAD, base_branch: "main", body: null, finding_ids: [] }));
  });

  test("drafts alone are enough for a comment review", async () => {
    const { fetchMock } = open({ "POST /api/pulls/p7/review/submit": () => json(201, reviewRecord()) }, page({ comments: [comment()] }));
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/submit")).toEqual({ event: "COMMENT", head_sha: HEAD, base_branch: "main", body: null, finding_ids: [] }));
  });

  test("a review GitHub has not confirmed blocks a second one, and past reviews link to GitHub", async () => {
    open(
      {},
      page({
        comments: [comment()],
        reviews: [reviewRecord({ review_id: "r2", state: "pending", github_url: null }), reviewRecord({ body: "Close, but fix the 202." })],
      }),
    );
    await screen.findByRole("form", { name: "Your verdict" });
    expect(form().getByRole("button", { name: "Submit review" })).toHaveAttribute("aria-disabled", "true");
    expect(form().getByText("A review is being submitted to GitHub…")).toBeInTheDocument();
    const past = within(screen.getByRole("region", { name: "Past reviews" }));
    expect(past.getByText("Close, but fix the 202.")).toBeInTheDocument();
    expect(past.getByRole("link", { name: "Open on GitHub" })).toHaveAttribute("href", expect.stringContaining("pullrequestreview-1"));
  });

  test("a refused submit shows the reason and keeps the form", async () => {
    open({ "POST /api/pulls/p7/review/submit": () => json(502, { detail: "GitHub refused the review" }) }, page({ comments: [comment()] }));
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.type(form().getByRole("textbox", { name: "Review body" }), "Words");
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub refused the review");
    expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue("Words");
  });

  test("a pull request that was merged meanwhile (409) replaces the bar with the merged note", async () => {
    let merged = false;
    open(
      {
        "GET /api/pulls/p7/review": () =>
          json(200, page({ comments: [comment()], pr: { ...PR, state: merged ? "merged" : "open", merged_at: merged ? "2026-11-21T12:00:00Z" : null } })),
        "POST /api/pulls/p7/review/submit": () => {
          merged = true;
          return json(409, { detail: "the pull request is merged", code: "pull_request_merged" });
        },
      },
    );
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));
    expect(await screen.findByRole("group", { name: "Merged" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Your verdict" })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  const NEW_HEAD = "9999999abcdef";

  test("a push found by the submit (409) re-reads the page, keeps the text and says what happened", async () => {
    let head = HEAD;
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () => json(200, page({ pr: { ...PR, head_sha: head } })),
      "POST /api/pulls/p7/review/submit": () => {
        if (head === NEW_HEAD) return json(201, reviewRecord());
        head = NEW_HEAD;
        return json(409, { detail: "the pull request has other commits", code: "head_moved" });
      },
    });
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.type(form().getByRole("textbox", { name: "Review body" }), "Looks fine.");
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("New commits were pushed while you were reading");
    expect(screen.getByRole("alert")).toHaveTextContent("9999999");
    expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue("Looks fine.");
    const submit = form().getByRole("button", { name: "Submit review" });
    expect(submit).toHaveAttribute("aria-disabled", "true");

    await userEvent.click(form().getByRole("button", { name: "I have read it" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.click(submit);
    await waitFor(() => expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue(""));
    const bodies = fetchMock.mock.calls.filter(([u]) => u === "/api/pulls/p7/review/submit").map(([, init]) => JSON.parse(String(init?.body)));
    expect(bodies.map((b: { head_sha: string }) => b.head_sha)).toEqual([HEAD, NEW_HEAD]);
  });

  test("a push that reaches the open page by itself also stops Submit and Merge until it is read", async () => {
    let head = HEAD;
    const approved = { reviews: [reviewRecord({ event: "APPROVE" })], merge: { available: true, reason: null } };
    open({ "GET /api/pulls/p7/review": () => json(200, page({ ...approved, pr: { ...PR, head_sha: head } })) });
    expect(await screen.findByRole("button", { name: "Merge" })).toBeInTheDocument();
    head = NEW_HEAD;
    act(() => FakeEventSource.latest().emit("pull", { type: "pull", pull_ids: ["p7"] }));

    expect(await screen.findByRole("alert")).toHaveTextContent("New commits were pushed while you were reading");
    expect(screen.queryByRole("button", { name: "Merge" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have read it" }));
    expect(screen.getByRole("button", { name: "Merge" })).toBeInTheDocument();
  });

  test("a pull request sent to another branch meanwhile (409) is read again before the verdict goes", async () => {
    let base = "main";
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () => json(200, page({ pr: { ...PR, base_branch: base } })),
      "POST /api/pulls/p7/review/submit": () => {
        if (base === "release") return json(201, reviewRecord());
        base = "release";
        return json(409, { detail: "the pull request goes into another branch", code: "base_moved" });
      },
    });
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.type(form().getByRole("textbox", { name: "Review body" }), "Looks fine.");
    await userEvent.click(form().getByRole("button", { name: "Submit review" }));

    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("The base branch changed while you were reading");
    expect(notice).toHaveTextContent("release");
    expect(notice).not.toHaveTextContent("New commits");
    expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue("Looks fine.");
    const submit = form().getByRole("button", { name: "Submit review" });
    expect(submit).toHaveAttribute("aria-disabled", "true");

    await userEvent.click(form().getByRole("button", { name: "I have read it" }));
    await userEvent.click(submit);
    await waitFor(() => expect(form().getByRole("textbox", { name: "Review body" })).toHaveValue(""));
    const bodies = fetchMock.mock.calls.filter(([u]) => u === "/api/pulls/p7/review/submit").map(([, init]) => JSON.parse(String(init?.body)));
    expect(bodies.map((b: { base_branch: string }) => b.base_branch)).toEqual(["main", "release"]);
  });

  test("a merge refused because the base branch changed says so once", async () => {
    let base = "main";
    const approved = { reviews: [reviewRecord({ event: "APPROVE" })], merge: { available: true, reason: null } };
    open({
      "GET /api/pulls/p7/review": () => json(200, page({ ...approved, pr: { ...PR, base_branch: base } })),
      "POST /api/pulls/p7/review/merge": () => {
        base = "release";
        return json(409, { detail: "the pull request goes into another branch", code: "base_moved" });
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Merge" }));
    await screen.findByText("The base branch changed while you were reading.");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Merge" })).not.toBeInTheDocument();
  });

  test("a pull request of a repository nobody knows says so", async () => {
    open({
      "GET /api/pulls/p7/review": () =>
        json(409, { detail: "Beacon does not know which repository this pull request is in", code: "repository_unknown" }),
    });
    expect(await screen.findByRole("heading", { name: "Its repository is not known" })).toBeInTheDocument();
  });

  test("an approved pull request offers Merge, which merges it and shows the merged note", async () => {
    let merged = false;
    const { fetchMock } = open({
      "GET /api/pulls/p7/review": () =>
        json(
          200,
          page({
            reviews: [reviewRecord({ event: "APPROVE" })],
            merge: merged ? { available: false, reason: "merged" } : { available: true, reason: null },
            pr: { ...PR, state: merged ? "merged" : "open", merged_at: merged ? "2026-11-21T12:00:00Z" : null },
          }),
        ),
      "POST /api/pulls/p7/review/merge": () => {
        merged = true;
        return new Response(null, { status: 204 });
      },
    });
    await screen.findByRole("form", { name: "Your verdict" });
    await userEvent.click(form().getByRole("button", { name: "Merge" }));
    expect(await screen.findByRole("group", { name: "Merged" })).toBeInTheDocument();
    expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/merge")).toEqual({ head_sha: HEAD, base_branch: "main" });
  });

  test("without an approval there is no Merge", async () => {
    open();
    await screen.findByRole("form", { name: "Your verdict" });
    expect(screen.queryByRole("button", { name: "Merge" })).not.toBeInTheDocument();
  });

  test("a merged pull request has no Submit, only a note that says what the last review was", async () => {
    open(
      {},
      page({
        pr: { ...PR, state: "merged", merged_at: "2026-11-21T12:00:00Z" },
        reviews: [reviewRecord({ event: "APPROVE" })],
      }),
    );
    const note = await screen.findByRole("group", { name: "Merged" });
    expect(note).toHaveTextContent("You approved it; a new review would not change the merge.");
    expect(screen.queryByRole("button", { name: /Submit/ })).not.toBeInTheDocument();
    expect(within(note).getByRole("link", { name: "Open on GitHub" })).toBeInTheDocument();
  });

  test("a phone's bar opens a sheet where the verdict is chosen and sent", async () => {
    stubViewport(true);
    const { fetchMock } = open({ "POST /api/pulls/p7/review/submit": () => json(201, reviewRecord()) }, page({ comments: [comment()] }));
    const bar = await screen.findByRole("group", { name: "Your verdict" });
    expect(within(bar).getByText("1 draft goes with it")).toBeInTheDocument();
    await userEvent.click(within(bar).getByRole("button", { name: "Submit" }));
    const sheet = screen.getByRole("dialog", { name: "Your verdict" });
    await userEvent.click(within(sheet).getByRole("radio", { name: /Request changes/ }));
    await userEvent.type(within(sheet).getByRole("textbox", { name: "Review body" }), "Fix it.");
    expect(fetchMock.mock.calls.some(([u]) => u === "/api/pulls/p7/review/submit")).toBe(false);
    await userEvent.click(within(sheet).getByRole("button", { name: "Submit review to GitHub" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/submit")).toEqual({ event: "REQUEST_CHANGES", head_sha: HEAD, base_branch: "main", body: "Fix it.", finding_ids: [] }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Your verdict" })).not.toBeInTheDocument());
  });
});

describe("acceptance criteria", () => {
  const criteriaTask = (criteria: Criterion[]) => ({ criteria, criteria_total: criteria.length });

  test("the owner ticks a criterion against its text, and the count follows", async () => {
    const first = criterion();
    const ticked = criterion({ owner_checked_at: "2026-11-21T12:00:00Z" });
    let current = [first];
    const { fetchMock } = open(
      {
        "GET /api/tasks/t1": () => json(200, task({ title: "Fix the flaky test", ...criteriaTask(current) })),
        "PUT /api/tasks/t1/criteria/1": () => {
          current = [ticked];
          return json(200, task({ title: "Fix the flaky test", ...criteriaTask(current) }));
        },
      },
    );
    const card = within(await screen.findByRole("region", { name: "What it must do" }));
    expect(card.getByText("0 of 1")).toBeInTheDocument();
    await userEvent.click(card.getByRole("checkbox", { name: /Exports respect the filters/ }));
    await waitFor(() => expect(bodyOf(fetchMock, "PUT", "/api/tasks/t1/criteria/1")).toEqual({ checked: true, text_sha: "sha1" }));
    expect(await card.findByText("1 of 1")).toBeInTheDocument();
  });

  test("a criterion whose text changed is refused and the list is read again", async () => {
    let calls = 0;
    open({
      "GET /api/tasks/t1": () => {
        calls += 1;
        return json(200, task({ title: "Fix the flaky test", ...criteriaTask([criterion({ text: calls > 1 ? "A new text" : "Exports respect the filters", text_sha: calls > 1 ? "sha2" : "sha1" })]) }));
      },
      "PUT /api/tasks/t1/criteria/1": () => json(409, { detail: "the criterion changed", code: "criteria_changed" }),
    });
    await userEvent.click(await screen.findByRole("checkbox", { name: /Exports respect the filters/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A criterion changed since you opened this page");
    expect(await screen.findByRole("checkbox", { name: /A new text/ })).not.toBeChecked();
  });

  test("a criterion the session ticked says so, and only the owner's check counts", async () => {
    open({ "GET /api/tasks/t1": () => json(200, task({ title: "Fix the flaky test", ...criteriaTask([criterion({ session_checked_at: "2026-11-21T11:00:00Z" })]) })) });
    expect(await screen.findByText(/The session says it is met/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Exports respect the filters/ })).not.toBeChecked();
  });

  test("a phone shows them open, since they are ticked there", async () => {
    stubViewport(true);
    open({ "GET /api/tasks/t1": () => json(200, task({ title: "Fix the flaky test", ...criteriaTask([criterion({ owner_checked_at: "2026-11-21T12:00:00Z" })]) })) });
    expect(await screen.findByRole("checkbox", { name: /Exports respect the filters/ })).toBeVisible();
    expect(screen.getByText("1 of 1")).toBeInTheDocument();
  });
});

describe("asking the agent", () => {
  test("asks about a line and says where the question went", async () => {
    const { fetchMock } = open(
      { "POST /api/pulls/p7/review/consult": () => json(201, { session_id: "s9", message_id: "m1" }) },
      page({ comments: [comment({ line: 3 })] }),
      "/pulls/p7?tab=files",
    );
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    await userEvent.click(within(diff).getByRole("button", { name: "Ask the agent" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Question" }), "Why here?");
    await userEvent.click(screen.getByRole("button", { name: "Send question" }));
    expect(await screen.findByRole("link", { name: "s9" })).toHaveAttribute("href", "/sessions/s9");
    expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/consult")).toEqual({ path: "src/app.py", line: 3, question: "Why here?" });
  });

  test("asking about a whole file sends no line", async () => {
    const { fetchMock } = open(
      { "POST /api/pulls/p7/review/consult": () => json(201, { session_id: "s9", message_id: "m1" }) },
      page(),
      "/pulls/p7?tab=files",
    );
    const pane = within(await screen.findByRole("region", { name: "Changes in src/app.py" }));
    await userEvent.click(pane.getByRole("button", { name: "Ask the agent" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Question" }), "What is this file for?");
    await userEvent.click(screen.getByRole("button", { name: "Send question" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/consult")).toEqual({ path: "src/app.py", line: null, question: "What is this file for?" }));
  });

  test("the header asks about the whole pull request without asking for a file", async () => {
    const { fetchMock } = open(
      { "POST /api/pulls/p7/review/consult": () => json(201, { session_id: "s9", message_id: "m1" }) },
      page(),
      "/pulls/p7?tab=comments",
    );
    await userEvent.click(await screen.findByRole("button", { name: "Ask the agent" }));
    const dialog = within(screen.getByRole("dialog", { name: "Ask the agent" }));
    expect(dialog.queryByLabelText("File")).not.toBeInTheDocument();
    expect(dialog.getByText("About the whole pull request")).toBeInTheDocument();
    await userEvent.type(dialog.getByRole("textbox", { name: "Question" }), "Why two commits?");
    await userEvent.click(dialog.getByRole("button", { name: "Send question" }));
    await waitFor(() => expect(bodyOf(fetchMock, "POST", "/api/pulls/p7/review/consult")).toEqual({ question: "Why two commits?" }));
  });

  test("a refusal of the question is shown and the question kept", async () => {
    open(
      { "POST /api/pulls/p7/review/consult": () => json(409, { detail: "no session has held this task yet" }) },
      page(),
      "/pulls/p7?tab=comments",
    );
    await userEvent.click(await screen.findByRole("button", { name: "Ask the agent" }));
    await userEvent.click(screen.getByRole("dialog", { name: "Ask the agent" }).querySelector("textarea")!);
    await userEvent.type(screen.getByRole("textbox", { name: "Question" }), "Hello?");
    await userEvent.click(screen.getByRole("button", { name: "Send question" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no session has held this task yet");
    expect(screen.getByRole("textbox", { name: "Question" })).toHaveValue("Hello?");
  });

  test("with no session to ask the button says so instead of opening", async () => {
    open({}, page({ consult_session_id: null }), "/pulls/p7?tab=comments");
    const ask = await screen.findByRole("button", { name: "Ask the agent" });
    expect(ask).toHaveAttribute("aria-disabled", "true");
    expect(ask).toHaveAccessibleDescription("No session has held this task yet: there is nobody to ask.");
  });
});

describe("fixes of the wave B review", () => {
  const second = () => {
    const two = page();
    two.files = [two.files[0], { ...two.files[0], path: "src/other.py" }];
    return two;
  };

  test("switching file drops a comment being written, so it is never saved to the other file", async () => {
    open({}, second(), "/pulls/p7?tab=files");
    await userEvent.click(await screen.findByRole("button", { name: "Comment on line 2" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Your comment on line 2" }), "Half written");
    await userEvent.click(screen.getByRole("button", { name: "Next file" }));
    expect(await screen.findByRole("region", { name: "Diff of src/other.py" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: /Your comment/ })).not.toBeInTheDocument();
  });

  test("a criterion box stays focusable while it saves", async () => {
    open({
      "GET /api/tasks/t1": () => json(200, task({ title: "Fix", criteria: [criterion()], criteria_total: 1 })),
      "PUT /api/tasks/t1/criteria/1": () => new Promise<Response>(() => undefined) as unknown as Response,
    });
    const box = await screen.findByRole("checkbox", { name: /Exports respect the filters/ });
    await userEvent.click(box);
    await waitFor(() => expect(box).toHaveAttribute("aria-disabled", "true"));
    expect(box).not.toBeDisabled();
  });

  test("a bidi control in a path is written out and the path is isolated", async () => {
    const evil = page({ comments: [comment({ path: "src/invoice\u202Etxt.exe" })] });
    evil.files = [{ ...evil.files[0], path: "src/invoice\u202Etxt.exe" }];
    open({}, evil, "/pulls/p7?tab=files");
    await screen.findByRole("region", { name: /Diff of/ });
    expect(screen.getAllByText(/invoice\\u202etxt\.exe/).length).toBeGreaterThan(0);
    expect(document.body.innerHTML).not.toContain("\u202E");
    expect(document.querySelector("bdi")).not.toBeNull();
  });

  test("a diff line holding a bidi control is written out and carries a visible warning", async () => {
    const evil = page();
    evil.files[0] = { ...evil.files[0], patch: "@@ -1,1 +1,2 @@\n line one\n+if (admin\u202E) {" };
    open({}, evil, "/pulls/p7?tab=files");
    const diff = await screen.findByRole("region", { name: "Diff of src/app.py" });
    expect(within(diff).getByText("bidirectional control characters")).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("\u202E");
  });

  test("the poll re-reads the page once when the run ends, not on every tick", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let pageReads = 0;
      const busy = page({ runs: [run({ status: "running", finished_at: null })] });
      open({
        "GET /api/pulls/p7/review": () => {
          pageReads += 1;
          return json(200, busy);
        },
        "GET /api/pulls/p7/review/activity": () => json(200, activityOf(page({ runs: [run()] }))),
      });
      await screen.findByRole("heading", { name: "Reviewing" });
      await vi.advanceTimersByTimeAsync(12_000);
      expect(pageReads).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  test("a second busy period re-reads the page too when the poll already finds it over", async () => {
    // The page read is slow (GitHub): it can see a run as running that has ended by the time the
    // first poll asks, and that must not leave the page "busy" for good.
    const running = page({ runs: [run({ status: "running", finished_at: null })] });
    const ended = page({ runs: [run()] });
    const reads = [running, ended, running, ended];
    let pageReads = 0;
    open({
      "GET /api/pulls/p7/review": () => json(200, reads[Math.min(pageReads++, reads.length - 1)]),
      "GET /api/pulls/p7/review/activity": () => json(200, activityOf(page({ runs: [run()] }))),
    });
    await screen.findByRole("heading", { name: "No findings" });
    await vi.waitFor(() => expect(pageReads).toBe(2));

    // Another change to the task: the page is read again and again sees a run as running.
    act(() => FakeEventSource.latest().emit("task", { type: "task", task_id: "t1" }));

    await vi.waitFor(() => expect(pageReads).toBe(4));
  });
});

describe("CI checks", () => {
  const url = "https://github.com/example/demo/actions/runs/1";
  const failed: ReviewPage["ci"] = {
    state: "failed",
    blocking: true,
    checks: [
      { name: "backend tests", state: "failed", required: true, url },
      { name: "lint", state: "passed", required: false, url },
    ],
    unread: [],
  };
  const refused = { available: false, reason: "required checks failed: 'backend tests'" };

  test("a failed required check is listed with its link, and Merge is off with a reason naming it", async () => {
    const { fetchMock } = open({}, page({ ci: failed, merge: refused }));
    const merge = await screen.findByRole("button", { name: "Merge" });
    expect(merge).toHaveAttribute("aria-disabled", "true");
    expect(merge).toHaveAccessibleDescription(/Required checks failed: 'backend tests'/);
    await userEvent.click(merge);
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/merge"))).toBe(false);

    await userEvent.click(screen.getByText("Checks"));
    const list = screen.getByRole("list", { name: "Checks of the head commit" });
    const [first] = within(list).getAllByRole("listitem");
    expect(within(first).getByRole("img", { name: "failed" })).toBeInTheDocument();
    expect(first).toHaveTextContent("required");
    expect(within(first).getByRole("link", { name: "backend tests on GitHub" })).toHaveAttribute("href", url);
  });

  test("checks GitHub did not let Beacon read are unknown, not passed", async () => {
    const ci: ReviewPage["ci"] = { state: "unknown", blocking: false, checks: [], unread: ["check_runs", "commit_statuses"] };
    open({ "GET /api/pulls/p7/review": () => json(200, page({ ci })) });
    expect(await screen.findByRole("img", { name: "CI state unknown" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /passed/ })).not.toBeInTheDocument();
  });
});

describe("the summary", () => {
  const summaries = {
    "GET /api/ai/status": () => json(200, aiStatus()),
    "POST /api/tldrs": () => json(200, tldr()),
    "GET /api/tldrs/td1": () => json(200, tldr()),
  };

  test("is one for the goal and every open finding, under the result of the review", async () => {
    const { fetchMock } = open(summaries, page({ runs: [run()], findings: [finding({ failure: LONG_TEXT })] }));
    await userEvent.click(await screen.findByRole("button", { name: "Summarize" }));

    const block = await screen.findByRole("region", { name: "Summary" });
    expect(bodyOf(fetchMock, "POST", "/api/tldrs")).toEqual({ kind: "review", ref: "p7" });
    const result = screen.getByRole("group", { name: "Findings" });
    expect(result.compareDocumentPosition(block) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("a dismissed finding is not something to summarize", async () => {
    open(summaries, page({ runs: [run()], findings: [finding({ failure: LONG_TEXT, state: "dismissed" })] }));
    await screen.findByRole("group", { name: "Findings" });
    await expect(screen.findByRole("button", { name: "Summarize" }, { timeout: 200 })).rejects.toThrow();
  });
});
