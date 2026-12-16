import { ApiError } from "./api/client";
import { blockedReason, hasPending, isLongReply, replyLength, replyRefusal } from "./sessionMessages";
import { sessionMessage } from "./test/fakes";

test("a reply's length counts characters the way the server does, not UTF-16 units", () => {
  expect(replyLength("abc")).toBe(3);
  expect(replyLength("😀😀")).toBe(2);
  expect(replyLength("")).toBe(0);
});

test("only a pending reply keeps the list refreshing", () => {
  expect(hasPending(undefined)).toBe(false);
  expect(hasPending([])).toBe(false);
  expect(
    hasPending([sessionMessage({ status: "delivered" }), sessionMessage({ status: "expired" })]),
  ).toBe(false);
  expect(hasPending([sessionMessage({ status: "delivered" }), sessionMessage()])).toBe(true);
});

test.each([
  ["a short line", false],
  ["x".repeat(241), true],
  ["1\n2\n3\n4", false],
  ["1\n2\n3\n4\n5", true],
])("a reply of %j needs Show more: %s", (text, long) => {
  expect(isLongReply(text)).toBe(long);
});

test.each([
  ["secret_detected", /secret/],
  ["too_many_pending", /Too many replies/],
  ["reply_not_pending", /already reached/],
  ["directives_off", /switched off/],
  ["tool_unsupported", /codex session/],
])("a refusal coded %s is explained in words, not in the server's", (code, words) => {
  const error = new ApiError(409, "the server's own wording (BEACON_DIRECTIVES_ENABLED)", { code });
  expect(replyRefusal(error, "codex")).toMatch(words);
  expect(replyRefusal(error, "codex")).not.toMatch(/BEACON_/);
});

test("a refusal with no code keeps the server's message", () => {
  expect(replyRefusal(new ApiError(500, "boom"), "codex")).toBe("boom");
  expect(replyRefusal(new Error("offline"), "codex")).toBe("offline");
});

test("Reply is blocked for the reason, in words", () => {
  expect(blockedReason("directives_off", "claude-code")).toMatch(/switched off/);
  expect(blockedReason("tool_unsupported", "codex")).toContain("codex");
});

test("a refusal for a session whose tool is not known does not leave a gap where the tool goes", () => {
  // A task's page names a session the capped list does not hold: it has no tool to name.
  expect(blockedReason("tool_unsupported", "")).toBe("Beacon cannot send text to this session.");
});
