import type { Tldr } from "../api/tldrs";

/** A text long enough to get a Summarize button. */
export const LONG_TEXT = "The retry in client.py has no limit. ".repeat(30);

/** A finished summary, as the API sends it; override what a test is about. */
export function tldr(overrides: Partial<Tldr> = {}): Tldr {
  return {
    tldr_id: "td1",
    kind: "task",
    ref: "t1",
    status: "done",
    stale: false,
    model: "openrouter/acme/small-model",
    content: {
      pl: {
        next_step: "Sprawdź `client.py:42`: retry nie ma limitu.",
        bottom_line: "Logowanie działa.",
        points: ["Testy przechodzą", "Dwie drobne uwagi"],
        watch_out: "Migracja usuwa kolumnę.",
      },
      en: {
        next_step: "Check `client.py:42`: the retry has no limit.",
        bottom_line: "Login works.",
        points: ["The tests pass", "Two small remarks"],
        watch_out: "The migration drops a column.",
      },
      omitted: 0,
    },
    error: null,
    created_at: "2026-11-21T12:00:00Z",
    finished_at: "2026-11-21T12:00:20Z",
    ...overrides,
  };
}

/** One that a worker has not finished. */
export const openTldr = (status: "queued" | "running", overrides: Partial<Tldr> = {}): Tldr =>
  tldr({ status, content: null, finished_at: null, ...overrides });
