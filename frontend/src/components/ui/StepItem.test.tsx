import { render, screen, within } from "@testing-library/react";
import { StepItem } from "./StepItem";

function Steps({ first, second }: { first: "done" | "active" | "todo"; second: "done" | "active" | "todo" }) {
  return (
    <ol>
      <StepItem number={1} state={first} title="Run this command" detail="On the new machine.">
        <button>Copy command</button>
      </StepItem>
      <StepItem number={2} state={second} title="Wait for the first report" last />
    </ol>
  );
}

test("the steps are an ordered list and the current one says so", () => {
  render(<Steps first="active" second="todo" />);

  const items = screen.getAllByRole("listitem");
  expect(items).toHaveLength(2);
  expect(items[0]).toHaveAttribute("aria-current", "step");
  expect(items[1]).not.toHaveAttribute("aria-current");
  expect(within(items[0]).getByRole("heading", { name: "Run this command" })).toBeInTheDocument();
  expect(within(items[0]).getByText("On the new machine.")).toBeInTheDocument();
  expect(within(items[0]).getByRole("button", { name: "Copy command" })).toBeInTheDocument();
});

test("a done step says so in words, and its number is replaced by a check that is not read", () => {
  render(<Steps first="done" second="active" />);

  const done = screen.getAllByRole("listitem")[0];
  expect(within(done).getByRole("heading")).toHaveAccessibleName("Run this command (done)");
  expect(done.querySelector("[aria-hidden='true']")).not.toHaveTextContent("1");
});
