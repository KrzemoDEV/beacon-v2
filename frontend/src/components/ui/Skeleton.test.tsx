import { render, screen } from "@testing-library/react";
import { Skeleton } from "./Skeleton";

test("skeletons are one busy group with one hidden label, however many bones are drawn", () => {
  const { container } = render(<Skeleton kind="row" count={3} label="Loading sessions" />);

  const group = container.firstElementChild;
  expect(group).toHaveAttribute("aria-busy", "true");
  expect(screen.getByText("Loading sessions")).toHaveClass("visually-hidden");
  expect(container.querySelectorAll(".ui-skeleton")).toHaveLength(3);
});

test("the bones are hidden from a screen reader: only the label is read", () => {
  const { container } = render(<Skeleton kind="card" label="Loading tasks" />);

  for (const bones of container.querySelectorAll(".ui-skeleton")) {
    expect(bones).toHaveAttribute("aria-hidden", "true");
  }
});

test("several groups do not make several status regions", () => {
  render(
    <>
      <Skeleton label="Loading sessions" />
      <Skeleton label="Loading tasks" />
    </>,
  );

  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

test("a page that is only a skeleton can announce its label", () => {
  render(<Skeleton announce label="Loading the task" />);

  expect(screen.getByRole("status")).toHaveTextContent("Loading the task");
});
