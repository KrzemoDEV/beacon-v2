import { render, screen } from "@testing-library/react";
import { DonutStat } from "./DonutStat";
import { StackedBar } from "./StackedBar";

test("a stacked bar's text alternative has every number", () => {
  render(
    <StackedBar
      label="Sessions of billing-api"
      segments={[
        { label: "working", count: 2, tone: "working" },
        { label: "waiting", count: 1, tone: "waiting" },
        { label: "error", count: 0, tone: "error" },
      ]}
    />,
  );

  expect(screen.getByRole("img", { name: "Sessions of billing-api: 2 working, 1 waiting" })).toBeInTheDocument();
});

test("a stacked bar's segments are as wide as their counts, and a zero has none", () => {
  const { container } = render(
    <StackedBar
      label="Sessions"
      segments={[
        { label: "working", count: 3, tone: "working" },
        { label: "done", count: 1, tone: "done" },
        { label: "idle", count: 0, tone: "idle" },
      ]}
    />,
  );

  const grow = Array.from(container.querySelectorAll<HTMLElement>("span")).map((span) => span.style.flexGrow);
  expect(grow).toEqual(["3", "1"]);
});

test("a stacked bar with nothing to show says none and is an empty track", () => {
  render(<StackedBar label="Sessions of docs" segments={[{ label: "working", count: 0, tone: "working" }]} />);

  const bar = screen.getByRole("img", { name: "Sessions of docs: none" });
  expect(bar).toHaveAttribute("data-empty", "true");
  expect(bar.children).toHaveLength(0);
});

const TASKS = [
  { label: "queued", count: 2, tone: "idle" },
  { label: "working", count: 3, tone: "working" },
  { label: "blocked", count: 0, tone: "waiting" },
  { label: "done", count: 5, tone: "done" },
] as const;

test("a donut's sentence names the total and every count that is not zero", () => {
  render(<DonutStat slices={TASKS} label="tasks" />);

  expect(screen.getByRole("img", { name: "10 tasks: 2 queued, 3 working, 5 done" })).toBeInTheDocument();
});

test("a donut draws one arc per slice that has something, proportional to its count", () => {
  const { container } = render(<DonutStat slices={TASKS} label="tasks" />);

  const arcs = Array.from(container.querySelectorAll("circle.ui-donut-arc"));
  expect(arcs).toHaveLength(3);
  const length = (arc: Element) => Number(arc.getAttribute("stroke-dasharray")?.split(" ")[0]);
  const [queued, working, done] = arcs.map(length);
  // With the 2 px gap added back, 3 counts take 1.5 times the room of 2, and 5 take 2.5 times.
  expect((working + 2) / (queued + 2)).toBeCloseTo(1.5);
  expect((done + 2) / (queued + 2)).toBeCloseTo(2.5);
});

test("the total is in the centre unless a value is given; the legend lists every slice", () => {
  const { rerender } = render(<DonutStat slices={TASKS} label="tasks" />);
  expect(screen.getByText("10")).toBeInTheDocument();
  expect(screen.getByText("blocked")).toBeInTheDocument();

  rerender(<DonutStat slices={TASKS} label="tasks" value="7 open" />);
  expect(screen.getByText("7 open")).toBeInTheDocument();
});

test("the legend repeats what the sentence says, so it is hidden from a screen reader", () => {
  const { container } = render(<DonutStat slices={TASKS} label="tasks" />);

  expect(container.querySelector(".ui-donut-legend")).toHaveAttribute("aria-hidden", "true");
});

test("a custom centre value is in the sentence, since the centre is not read", () => {
  render(<DonutStat slices={TASKS} label="tasks" value="92%" />);

  expect(screen.getByRole("img", { name: "tasks, 92%: 2 queued, 3 working, 5 done" })).toBeInTheDocument();
});

test("a donut with no counts is an empty track and says none", () => {
  const { container } = render(<DonutStat slices={[{ label: "queued", count: 0, tone: "idle" }]} label="tasks" />);

  expect(screen.getByRole("img", { name: "0 tasks: none" })).toBeInTheDocument();
  expect(container.querySelectorAll("circle.ui-donut-arc")).toHaveLength(0);
});
