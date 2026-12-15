import type { TaskStatus } from "../../api/client";
import { cx, taskTone } from "./tones";

test.each<[TaskStatus, string]>([
  ["queued", "idle"],
  ["assigned", "working"],
  ["in_progress", "working"],
  ["blocked", "waiting"],
  ["review", "review"],
  ["done", "done"],
  ["failed", "error"],
  ["cancelled", "idle"],
])("task status %s has the %s hue", (status, tone) => {
  expect(taskTone(status)).toBe(tone);
});

test("cx joins the names it is given and skips the empty ones", () => {
  expect(cx("a", false, undefined, "b", null, "")).toBe("a b");
});
