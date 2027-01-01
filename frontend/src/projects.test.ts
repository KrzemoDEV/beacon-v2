import { project } from "./test/fakes";
import {
  filterCounts,
  waitLabel,
  matchesFilter,
  repoLine,
  repoName,
  slugify,
  sortProjects,
  summarize,
} from "./projects";

describe("repoLine", () => {
  test("names the repositories by their last path segment", () => {
    const p = project({ slug: "billing-api", repos: ["github.com/nw/billing-api.git", "github.com/nw/billing-workers"] });
    expect(repoLine(p)).toBe("2 repos: billing-api, billing-workers");
  });

  test("is dropped when the only repository is named like the slug, and when there is none", () => {
    expect(repoLine(project({ slug: "docs", repos: ["github.com/nw/docs"] }))).toBeNull();
    expect(repoLine(project({ slug: "x", repos: [] }))).toBeNull();
    expect(repoLine(project({ slug: "site", repos: ["github.com/nw/docs"] }))).toBe("1 repo: docs");
  });

  test("a remote without a path is its own name", () => {
    expect(repoName("origin")).toBe("origin");
    expect(repoName("github.com/nw/app/")).toBe("app");
  });
});

describe("sortProjects", () => {
  test("proposals waiting first (most first), then the name without regard to case", () => {
    const sorted = sortProjects([
      project({ slug: "b", name: "beta" }),
      project({ slug: "a", name: "Alpha" }),
      project({ slug: "c", name: "Zed", pending_proposals: 1 }),
      project({ slug: "d", name: "Yak", pending_proposals: 3 }),
    ]);
    expect(sorted.map((p) => p.slug)).toEqual(["d", "c", "a", "b"]);
  });
});

describe("filters", () => {
  const live = [
    project({ slug: "a", pending_proposals: 2, kb_path: "projects/a" }),
    project({ slug: "b", kb_path: null }),
    project({ slug: "c", pending_proposals: 1, kb_path: null }),
  ];

  test("Waiting on you is the projects with proposals; No KB the ones without a path", () => {
    expect(live.filter((p) => matchesFilter(p, "waiting")).map((p) => p.slug)).toEqual(["a", "c"]);
    expect(live.filter((p) => matchesFilter(p, "nokb")).map((p) => p.slug)).toEqual(["b", "c"]);
    expect(filterCounts(live)).toEqual({ all: 3, waiting: 2, nokb: 2 });
  });
});

describe("summarize", () => {
  test("counts active projects only and names the oldest waiting proposal", () => {
    const s = summarize([
      project({
        slug: "a",
        pending_proposals: 2,
        oldest_pending_at: "2026-11-20T00:00:00Z",
        sessions_by_status: { idle: 1, working: 2, ready: 0, waiting: 1, error: 0, done: 0 },
      }),
      project({
        slug: "b",
        pending_proposals: 1,
        oldest_pending_at: "2026-11-10T00:00:00Z",
        sessions_by_status: { idle: 0, working: 0, ready: 0, waiting: 0, error: 1, done: 3 },
      }),
      project({ slug: "old", archived_at: "2026-11-01T00:00:00Z", pending_proposals: 9, oldest_pending_at: "2026-10-01T00:00:00Z" }),
    ]);
    expect(s).toMatchObject({
      active: 2,
      archived: 1,
      sessions: 8,
      working: 2,
      waiting: 1,
      error: 1,
      proposals: 3,
      oldestPending: "2026-11-10T00:00:00Z",
      withProposals: ["a", "b"],
    });
  });
});

describe("slugify", () => {
  test("makes what the server accepts", () => {
    expect(slugify("Payments SDK")).toBe("payments-sdk");
    expect(slugify("  Ünïcode & more!! ")).toBe("unicode-more");
    expect(slugify("---")).toBe("");
    expect(slugify("a".repeat(80))).toHaveLength(63);
  });
});

describe("waitLabel", () => {
  test("minutes, then hours up to two days, then days", () => {
    expect(waitLabel(45 * 60)).toBe("45 min");
    expect(waitLabel(30 * 3600)).toBe("30 h");
    expect(waitLabel(47 * 3600)).toBe("47 h");
    expect(waitLabel(72 * 3600)).toBe("3 d");
    expect(waitLabel(20)).toBe("20 s");
  });
});
