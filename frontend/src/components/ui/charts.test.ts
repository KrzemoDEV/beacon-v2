import { describeCounts, donutArcs } from "./charts";

const C = 100;

test("each arc, with its gap, is as long as its share of the circle", () => {
  const arcs = donutArcs([2, 3, 5], C, 2);

  expect(arcs.map((arc) => arc.dash + 2)).toEqual([20, 30, 50]);
});

test("arcs follow one another: each starts where the previous one's share ended", () => {
  const arcs = donutArcs([2, 3, 5], C, 2);

  expect(arcs.map((arc) => arc.offset)).toEqual([0, 20, 50]);
});

test("a zero count has no arc and takes no room", () => {
  const arcs = donutArcs([0, 4, 0, 4], C, 2);

  expect(arcs[0].dash).toBe(0);
  expect(arcs[2].dash).toBe(0);
  expect(arcs[3].offset).toBe(50);
});

test("a single arc closes the circle with no gap", () => {
  expect(donutArcs([0, 7], C, 2)).toEqual([
    { dash: 0, offset: 0 },
    { dash: 100, offset: 0 },
  ]);
});

test("nothing counted means nothing drawn", () => {
  expect(donutArcs([0, 0], C, 2)).toEqual([
    { dash: 0, offset: 0 },
    { dash: 0, offset: 0 },
  ]);
});

test("a very small share is still visible", () => {
  expect(donutArcs([1, 500], C, 2)[0].dash).toBeGreaterThan(0);
});

test("the counts read as a sentence without the empty ones", () => {
  expect(describeCounts([
    { label: "queued", count: 2 },
    { label: "blocked", count: 0 },
    { label: "done", count: 5 },
  ])).toBe("2 queued, 5 done");
});
