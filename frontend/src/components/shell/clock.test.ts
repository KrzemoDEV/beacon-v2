import { formatCountdown } from "./clock";

test("a countdown reads minutes and two-digit seconds", () => {
  expect(formatCountdown(861)).toBe("14:21");
  expect(formatCountdown(900)).toBe("15:00");
  expect(formatCountdown(65)).toBe("1:05");
  expect(formatCountdown(5)).toBe("0:05");
});

test("a countdown rounds a part of a second up and never goes below zero", () => {
  expect(formatCountdown(4.2)).toBe("0:05");
  expect(formatCountdown(0)).toBe("0:00");
  expect(formatCountdown(-3)).toBe("0:00");
});
