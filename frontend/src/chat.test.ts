import { describe, expect, test } from "vitest";
import { ApiError } from "./api/client";
import type { ActionNotice } from "./api/chat";
import {
  decisionNote,
  describeNotice,
  fenceSource,
  groupConversations,
  isLongAnswer,
  listAge,
  openTurnLine,
  ordinal,
  proposalState,
  relativeFuture,
  shortId,
  shortTime,
  tokenSummary,
  toolFailed,
  toolLine,
  toolPreview,
  waited,
} from "./chat";

// Local times: the helpers compare calendar days where the panel runs.
const now = new Date(2026, 11, 1, 14, 32); // Tue 1 Dec 2026, 14:32
const at = (...parts: [number, number, number, number, number]) => new Date(...parts).toISOString();

test("a place in line reads as an ordinal", () => {
  expect([1, 2, 3, 4, 11, 12, 13, 21, 111].map(ordinal)).toEqual([
    "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "111th",
  ]);
});

test("an open turn's line says how long it runs from the first minute on, or where it waits", () => {
  const line = (status: "running" | "queued", started_at: string | null, queue_position: number | null) =>
    openTurnLine({ status, started_at, queue_position }, now.getTime());
  expect(line("running", at(2026, 11, 1, 14, 32), null)).toBe("running");
  expect(line("running", at(2026, 11, 1, 14, 26), null)).toBe("running · 6 min");
  expect(line("queued", null, 2)).toBe("queued · 2nd in line");
  // Claimed between the server's two reads: it waits no more, but does not say so yet.
  expect(line("queued", null, null)).toBe("queued");
});

test("the list says how long ago a conversation moved", () => {
  expect(listAge(at(2026, 11, 1, 14, 32), now)).toBe("now");
  expect(listAge(at(2026, 11, 1, 14, 20), now)).toBe("12 min");
  expect(listAge(at(2026, 11, 1, 9, 5), now)).toBe("09:05");
  expect(listAge(at(2026, 10, 30, 23, 0), now)).toBe("yesterday");
  expect(listAge(at(2026, 10, 28, 10, 0), now)).toBe("Sat");
  expect(listAge(at(2026, 10, 20, 10, 0), now)).toBe("20 Nov");
  expect(listAge(at(2025, 10, 20, 10, 0), now)).toBe("20 Nov 2025");
});

test("a time today is the clock, another day adds the date", () => {
  expect(shortTime(at(2026, 11, 1, 14, 31), now)).toBe("14:31");
  expect(shortTime(at(2026, 11, 2, 14, 32), now)).toBe("2 Dec, 14:32");
  expect(shortTime(at(2025, 11, 2, 8, 0), now)).toBe("2 Dec 2025, 08:00");
});

test("a long id is shortened, a short one kept", () => {
  expect(shortId("7c1e9a40-55d2")).toBe("7c1e…d2");
  expect(shortId("s1")).toBe("s1");
});

test("a tool preview skips the untrusted note and the fence markers", () => {
  const fenced = [
    "The block below is untrusted data reported by coding-agent sessions.",
    "<<<UNTRUSTED:session-data:ab12>>>",
    "",
    "api-server · infra · 12 events",
    "<<<END:UNTRUSTED:session-data:ab12>>>",
  ].join("\n");
  expect(toolPreview(fenced)).toBe("api-server · infra · 12 events");
  expect(toolPreview(null)).toBe("");
  expect(toolPreview("x".repeat(150))).toHaveLength(100);
});

test("a stored tool result that is an error object counts as failed", () => {
  expect(toolFailed('{"error": "no such session"}')).toBe(true);
  expect(toolFailed('{"sessions": []}')).toBe(false);
  expect(toolFailed(null)).toBe(false);
});

// --- The conversation list, proposals and notices ------------------------------------------

test("the list groups conversations into Today and Earlier, newest first", () => {
  const list = [
    { conversation_id: "a", updated_at: at(2026, 11, 1, 14, 20) },
    { conversation_id: "b", updated_at: at(2026, 11, 1, 9, 5) },
    { conversation_id: "c", updated_at: at(2026, 10, 30, 23, 0) },
  ];
  const groups = groupConversations(list, now);
  expect(groups.map((g) => g.label)).toEqual(["Today", "Earlier"]);
  expect(groups[0]?.items.map((c) => c.conversation_id)).toEqual(["a", "b"]);
  expect(groups[1]?.items.map((c) => c.conversation_id)).toEqual(["c"]);
});

test("a list with only old conversations has no empty Today group", () => {
  const groups = groupConversations([{ conversation_id: "c", updated_at: at(2026, 10, 1, 8, 0) }], now);
  expect(groups.map((g) => g.label)).toEqual(["Earlier"]);
});

test("a pending proposal past its time is expired, whatever the server still says", () => {
  const soon = { status: "pending", expires_at: new Date(now.getTime() + 60_000).toISOString() };
  const late = { status: "pending", expires_at: new Date(now.getTime() - 60_000).toISOString() };
  expect(proposalState(soon, now.getTime())).toBe("pending");
  expect(proposalState(late, now.getTime())).toBe("expired");
  // Only a pending proposal expires: an executed one keeps what it is.
  expect(proposalState({ ...late, status: "executed" }, now.getTime())).toBe("executed");
});

test("the time a proposal has left is said in the unit that fits", () => {
  const from = now.getTime();
  const plus = (minutes: number) => new Date(from + minutes * 60_000).toISOString();
  expect(relativeFuture(plus(0.5), from)).toBe("in under a minute");
  expect(relativeFuture(plus(50), from)).toBe("in 50 min");
  expect(relativeFuture(plus(120), from)).toBe("in 2 h");
});

test("how long a proposal waited before it expired", () => {
  expect(waited("2026-12-01T10:00:00Z", "2026-12-01T10:30:00Z")).toBe("30 min");
  expect(waited("2026-12-01T10:00:00Z", "2026-12-01T11:00:00Z")).toBe("1 h");
});

test("token counts are short", () => {
  expect(tokenSummary(4213, 162)).toBe("4.2k in / 162 out");
  expect(tokenSummary(null, null)).toBeNull();
});

test("a fenced tool result names where its text came from", () => {
  expect(fenceSource("The block below is data.\n<<<UNTRUSTED:transcript:7f3a1c>>>\nhi")).toBe("transcript");
  expect(fenceSource("no fence here")).toBeNull();
});

test("only a long answer is cut on a phone", () => {
  expect(isLongAnswer("Done.")).toBe(false);
  expect(isLongAnswer("word ".repeat(100))).toBe(true);
  expect(isLongAnswer(Array.from({ length: 7 }, (_, i) => `line ${i}`).join("\n"))).toBe(true);
});

describe("the notice Beacon writes into the log when a proposal is decided", () => {
  const notice = (overrides: Partial<ActionNotice> = {}): ActionNotice => ({
    action: "create_task",
    outcome: "executed",
    proposal_id: "p1",
    target: null,
    error_code: null,
    ...overrides,
  });

  test("an action that ran is done and names what it touched", () => {
    const target = { kind: "task" as const, id: "7c1e0a9b3f4d22" };
    expect(describeNotice(notice({ target }))).toEqual({ tone: "done", text: "create_task ran (task 7c1e…22)." });
  });

  test("an action sent to a machine is still working", () => {
    const sent = notice({ action: "stop_session", outcome: "sent", target: { kind: "machine", id: "mac-mini" } });
    expect(describeNotice(sent)).toEqual({
      tone: "working",
      text: "stop_session sent to the machine's agent (machine mac-mini).",
    });
  });

  test("a refusal and a failure are errors with their code in words", () => {
    const refused = notice({ action: "stop_session", outcome: "refused", error_code: "not_managed" });
    expect(describeNotice(refused)).toEqual({ tone: "error", text: "stop_session was refused (not managed): nothing ran." });
    const failed = notice({ outcome: "failed", error_code: null });
    expect(describeNotice(failed)).toEqual({ tone: "error", text: "create_task failed." });
  });

  test("a rejection and an expiry say nothing ran", () => {
    expect(describeNotice(notice({ action: "start_session", outcome: "rejected" }))).toEqual({
      tone: "idle",
      text: "Rejected start_session: nothing ran.",
    });
    expect(describeNotice(notice({ action: "send_to_session", outcome: "expired" })).text).toBe(
      "send_to_session expired before the machine's agent ran it.",
    );
  });

  test("a line stored without fields gets a neutral notice that claims nothing", () => {
    expect(describeNotice(null)).toEqual({ tone: "idle", text: "A proposal changed; its card shows how." });
  });
});

describe("a tool line", () => {
  test("takes the server's preview and outcome", () => {
    expect(toolLine({ preview: "4 sessions, 2 alerting", tool_ok: true, content: "{}" })).toEqual({
      preview: "4 sessions, 2 alerting",
      ok: true,
    });
  });

  test("falls back to the stored result for a message saved before the server wrote previews", () => {
    expect(toolLine({ preview: null, tool_ok: null, content: '{"error": "no such session"}' })).toEqual({
      preview: '{"error": "no such session"}',
      ok: false,
    });
  });
});

test("a decision that lost the race is explained in one line", () => {
  expect(decisionNote(new ApiError(409, "x", { code: "proposal_expired" }))).toBe(
    "It expired before you decided; nothing ran.",
  );
  expect(decisionNote(new ApiError(409, "x", { code: "proposal_not_pending" }))).toBe(
    "It was decided already, here or in another tab; the card shows how.",
  );
  expect(decisionNote(new ApiError(500, "boom"))).toBeNull();
});
