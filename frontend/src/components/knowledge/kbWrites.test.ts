import type { KbWrite } from "../../api/kb";
import { needsAttention, safeKbHref, writeKind, writeLamp, writeProblems, writeSentence } from "./kbWrites";

const NOW = Date.parse("2026-12-15T12:00:00Z");
const minutesAgo = (n: number) => new Date(NOW - n * 60_000).toISOString();

function write(overrides: Partial<KbWrite> = {}): KbWrite {
  return {
    id: 1,
    kind: "daily",
    path: "80-Agents/daily/2026-12-12.md",
    state: "ok",
    day: null,
    written_at: minutesAgo(12),
    conflict_at: null,
    conflict_reason: null,
    edited_at: null,
    state_changed_at: null,
    last_error: null,
    withheld_count: 0,
    private_left_out: 0,
    ...overrides,
  };
}

describe("writeSentence", () => {
  test("a conflict says who touched the page, when, and that Beacon stopped", () => {
    const sentence = writeSentence(
      write({
        state: "conflict",
        conflict_reason: "edited",
        edited_at: minutesAgo(180),
        written_at: minutesAgo(1200),
      }),
      NOW,
    );
    expect(sentence).toBe("Edited by someone else 3 h ago, after Beacon wrote it 20 h ago. Beacon stopped writing it.");
  });

  test("a deleted page is called deleted, and an unknown edit time is left out", () => {
    const sentence = writeSentence(
      write({ state: "conflict", conflict_reason: "deleted", edited_at: null, written_at: minutesAgo(60) }),
      NOW,
    );
    expect(sentence).toBe("Deleted by someone else, after Beacon wrote it 1 h ago. Beacon stopped writing it.");
  });

  test("an error keeps the KB's own words and whether anything was ever written", () => {
    expect(writeSentence(write({ state: "error", last_error: "KB answered 503", written_at: null }), NOW)).toBe(
      "KB answered 503 · never written",
    );
    expect(writeSentence(write({ state: "error", last_error: "KB answered 503" }), NOW)).toBe(
      "KB answered 503 · written 12 min ago",
    );
  });

  test("a detached page says since when it is its editor's", () => {
    expect(writeSentence(write({ state: "detached", state_changed_at: minutesAgo(4320) }), NOW)).toBe(
      "Left to its editor 3 d ago; Beacon does not write it",
    );
  });

  test("an ok page counts what the last render held back", () => {
    const sentence = writeSentence(write({ private_left_out: 2, withheld_count: 1 }), NOW);
    expect(sentence).toBe(
      "Written 12 min ago · 2 private entries withheld · 1 entry withheld (possible secret)",
    );
  });
});

test("every state has a word next to its lamp, and an unknown one is shown as sent", () => {
  expect(writeLamp("conflict")).toEqual({ tone: "waiting", word: "conflict" });
  expect(writeLamp("detached")).toEqual({ tone: "stale", word: "detached" });
  expect(writeLamp("brand-new")).toEqual({ tone: "idle", word: "brand-new" });
});

test("a daily page is named with its day, read as a calendar date", () => {
  expect(writeKind(write({ day: "2026-12-12" }))).toBe("DAILY · 12 DEC");
  expect(writeKind(write({ kind: "digest", day: null }))).toBe("DIGEST");
});

test("only conflicts and errors need a human", () => {
  const pages = [write({ id: 1 }), write({ id: 2, state: "conflict" }), write({ id: 3, state: "detached" }), write({ id: 4, state: "error" })];
  expect(needsAttention(pages).map((page) => page.id)).toEqual([2, 4]);
  expect(writeProblems(pages)).toBe("1 conflict, 1 error");
  expect(writeProblems([write()])).toBe("");
});

describe("safeKbHref", () => {
  test("encodes each segment and keeps the slashes", () => {
    expect(safeKbHref("https://kb.example/view/", "a b/c#d.md")).toBe("https://kb.example/view/a%20b/c%23d.md");
  });

  test.each([null, "", "javascript:alert(1)", "//evil.example/x", "data:text/html,hi"])(
    "no link for the base %s",
    (base) => {
      expect(safeKbHref(base, "page.md")).toBeNull();
    },
  );
});
