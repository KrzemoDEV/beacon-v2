import { matchTypeahead } from "./typeahead";

const LABELS = ["Blocked", "Back to the queue", "Cancelled", "Done", "Failed"];

test.each([
  { typed: "d", current: 0, expected: 3 },
  { typed: "ca", current: 0, expected: 2 },
  { typed: "back", current: 4, expected: 1 },
  { typed: "x", current: 0, expected: -1 },
])("typing $typed from item $current selects item $expected", ({ typed, current, expected }) => {
  expect(matchTypeahead(LABELS, typed, current)).toBe(expected);
});

test("one letter pressed again walks through the items that start with it, wrapping round", () => {
  expect(matchTypeahead(LABELS, "b", -1)).toBe(0);
  expect(matchTypeahead(LABELS, "b", 0)).toBe(1);
  expect(matchTypeahead(LABELS, "bb", 1)).toBe(0);
});

test("a longer prefix may stay on the item already selected", () => {
  expect(matchTypeahead(LABELS, "bl", 0)).toBe(0);
});
