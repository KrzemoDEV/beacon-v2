import { describe, expect, test } from "vitest";
import type { LedgerCounts } from "../../api/ledger";
import { ledgerEntry } from "../../test/fakes";
import { brief, entryState, missingTargets, statusOptions, statusWord, tabCount, typesOf, writer } from "./ledgerView";

const zero = { all: 0, any_status: 0, needs_you: 0, accepted: 0, rejected: 0, hidden: 0, decided: 0 };
const counts: LedgerCounts = {
  total: 17,
  last_recorded_at: null,
  by_type: {
    decision: { ...zero, all: 4, any_status: 3, needs_you: 1, accepted: 2, decided: 1 },
    convention: { ...zero, all: 3, any_status: 3, needs_you: 1, accepted: 1, rejected: 1 },
    question: { ...zero, all: 1, any_status: 1 },
    finding: { ...zero, all: 3, any_status: 3, hidden: 2 },
  },
};

describe("type tabs and counts", () => {
  test("a tab sums the types it holds, and All sums every type", () => {
    expect(tabCount(counts, "decisions", "all")).toBe(7);
    expect(tabCount(counts, "decisions", "needs_you")).toBe(2);
    expect(tabCount(counts, "findings", "hidden")).toBe(2);
    expect(tabCount(counts, "all", "accepted")).toBe(3);
    expect(tabCount(counts, "checkpoints", "all")).toBe(0);
  });

  test("a tab asks the API for its own types; All asks for none", () => {
    expect(typesOf("decisions")).toBe("decision,convention");
    expect(typesOf("questions")).toBe("question,answer");
    expect(typesOf("all")).toBe("");
  });

  test("the status options carry the counts of the open type tab", () => {
    const options = statusOptions(counts, "decisions");
    expect(options.map((o) => o.value)).toEqual(["any", "needs_you", "accepted", "rejected", "hidden"]);
    expect(options[0].meta).toBe("6 entries · decided proposals hidden");
    expect(options[1].count).toBe(2);
    expect(options[2].meta).toBe("3 entries");
    expect(options[3].meta).toBe("1 entry");
  });

  test("the status options say nothing about counts until they are known, and omit a zero needs-you badge", () => {
    expect(statusOptions(undefined, "all").map((o) => o.meta)).toEqual([undefined, "open proposals", undefined, undefined, undefined]);
    expect(statusOptions(counts, "findings")[1].count).toBeUndefined();
  });
});

describe("what an entry says about itself", () => {
  test("a retraction or a quarantine wins over the status; a waiting proposal needs you", () => {
    const proposal = ledgerEntry({ type: "decision", status: "proposed" });
    expect(entryState(proposal, true)).toBe("needs");
    expect(entryState({ ...proposal, retracted: true }, true)).toBe("retracted");
    expect(entryState({ ...proposal, quarantined: true }, false)).toBe("quarantined");
    // The review queue shows a quarantined proposal too, so it still needs you.
    expect(entryState({ ...proposal, quarantined: true }, true)).toBe("needs");
    expect(entryState(ledgerEntry({ type: "decision", status: "accepted" }), false)).toBe("accepted");
    expect(entryState(ledgerEntry({ type: "finding" }), false)).toBe("none");
  });

  test("the status word is the meaning; a finding has none and a decided proposal says it was decided", () => {
    const finding = ledgerEntry();
    expect(statusWord(finding, "none")).toBeNull();
    const decided = ledgerEntry({ type: "decision", status: "proposed", decided_by_seq: 4 });
    expect(statusWord(decided, "none")).toEqual({ tone: "stale", label: "decided" });
    expect(statusWord(decided, "needs")?.label).toBe("needs you");
    expect(statusWord(ledgerEntry({ status: "superseded" }), "none")?.label).toBe("superseded");
  });

  test("the writer is you, Beacon, or the agent on its machine", () => {
    const base = ledgerEntry().provenance;
    expect(writer({ provenance: { ...base, actor_kind: "human" } })).toBe("you");
    expect(writer({ provenance: { ...base, actor_kind: "system" } })).toBe("Beacon");
    expect(writer({ provenance: base })).toBe("claude-code on mac-mini");
    expect(writer({ provenance: { ...base, agent: null, machine: null } })).toBe("agent");
  });
});

describe("link targets", () => {
  test("only ids that are not loaded are asked for, once each, in a stable order", () => {
    const a = ledgerEntry({ id: "01JAAAAAAAAAAAAAAAAAAAAAAA", seq: 2, supersedes: ["01JCCCCCCCCCCCCCCCCCCCCCCC"], derived_from: ["01JBBBBBBBBBBBBBBBBBBBBBBB"] });
    const b = ledgerEntry({ id: "01JBBBBBBBBBBBBBBBBBBBBBBB", seq: 1, answers: "01JCCCCCCCCCCCCCCCCCCCCCCC", refs: ["01JAAAAAAAAAAAAAAAAAAAAAAA", "01JDDDDDDDDDDDDDDDDDDDDDDD"] });
    expect(missingTargets([a, b])).toEqual(["01JCCCCCCCCCCCCCCCCCCCCCCC", "01JDDDDDDDDDDDDDDDDDDDDDDD"]);
    expect(missingTargets([a, b], 1)).toEqual(["01JCCCCCCCCCCCCCCCCCCCCCCC"]);
  });

  test("a summary is cut to its first line for a link", () => {
    expect(brief("one\ntwo")).toBe("one");
    expect(brief("x".repeat(100), 10)).toBe("xxxxxxxxxx…");
    expect(brief("short")).toBe("short");
  });
});
