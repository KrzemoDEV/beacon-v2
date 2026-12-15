import { describe, expect, test } from "vitest";
import { parseMarkdown } from "../../eventText";
import { ledgerEntry } from "../../test/fakes";
import { formatStale, guidelineCount, longAgo, proposalSummary, staleLabel } from "./projectView";

describe("staleness", () => {
  test.each([
    [60, "1 min"],
    [1_800, "30 min"],
    [7_200, "2 h"],
    [86_400, "1 day"],
    [172_800, "2 days"],
    [90, "2 min"],
  ])("%i seconds read as %s", (seconds, text) => {
    expect(formatStale(seconds)).toBe(text);
  });

  test("a project without its own threshold says it follows Beacon's", () => {
    expect(staleLabel(null, 900)).toBe("15 min (Beacon default)");
    expect(staleLabel(3_600, 900)).toBe("1 h");
  });
});

test("the guidelines count is the number of list items, whatever the lists", () => {
  const blocks = parseMarkdown("Intro\n\n- one\n- two\n\n1. three");
  expect(guidelineCount(blocks)).toBe(3);
  expect(guidelineCount(parseMarkdown("Just a sentence."))).toBe(0);
});

describe("the sentence under 'proposals wait for you'", () => {
  const replaces = { project: "demo", subject: "invoices/rounding", kb_ref: null, adr_preview_available: false, accepted: ledgerEntry({ seq: 101 }), proposal: ledgerEntry({ type: "decision" }) };
  const fresh = { project: "demo", subject: "workers/retries", kb_ref: null, adr_preview_available: false, accepted: null, proposal: ledgerEntry({ type: "convention" }) };

  test("names what each proposal replaces or starts, then what a verdict does", () => {
    expect(proposalSummary([replaces, fresh])).toBe(
      "invoices/rounding would replace #101; workers/retries is a new convention. Either verdict appends an entry; nothing is edited.",
    );
  });

  test("names three and counts the rest", () => {
    expect(proposalSummary([replaces, fresh, fresh, fresh, fresh])).toContain("; and 2 more.");
  });

  test("with nothing to name it still says what a verdict does", () => {
    expect(proposalSummary([])).toBe("Either verdict appends an entry; nothing is edited.");
  });
});

test("the long form of a time is in whole units", () => {
  const now = Date.parse("2026-12-15T12:00:00Z");
  expect(longAgo("2026-11-04T12:00:00Z", now)).toBe("41 days ago");
  expect(longAgo("2026-12-15T11:00:00Z", now)).toBe("1 hour ago");
  expect(longAgo("2026-12-15T11:59:30Z", now)).toBe("just now");
});
