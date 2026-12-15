import { approxTokens, sectionTitle } from "./digest";

test("a section title loses the trailing colon only", () => {
  expect(sectionTitle("Open questions and proposed decisions:")).toBe("Open questions and proposed decisions");
  expect(sectionTitle("Current decisions (accepted by a human):")).toBe("Current decisions (accepted by a human)");
});

test("tokens are estimated at four characters each, rounded up", () => {
  expect(approxTokens(0)).toBe(0);
  expect(approxTokens(1)).toBe(1);
  expect(approxTokens(1240)).toBe(310);
});
