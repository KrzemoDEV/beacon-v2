import { render, screen } from "@testing-library/react";
import { Button } from "./Button";
import { EmptyState } from "./EmptyState";

test("an empty state says what is missing and what to do, and offers the one action", () => {
  render(
    <EmptyState title="No sessions yet" actions={<Button variant="primary">Add a machine</Button>}>
      Install the reporter on a machine and start Claude Code there.
    </EmptyState>,
  );

  expect(screen.getByText("No sessions yet")).toBeInTheDocument();
  expect(screen.getByText(/Install the reporter/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add a machine" })).toBeInTheDocument();
});

test("an empty state that was there from the start is not a live region", () => {
  render(<EmptyState title="Nothing needs you" />);

  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

test("a filter that matches nothing can announce it", () => {
  render(<EmptyState live size="sm" title="No match" />);

  expect(screen.getByRole("status")).toHaveTextContent("No match");
});
