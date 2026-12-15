import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { FilterChip } from "./FilterChip";

function Chip() {
  const [on, setOn] = useState(false);
  return <FilterChip label="Transcript" count={186} on={on} onChange={setOn} tone="sessions" />;
}

test("a chip is a checkbox that toggles on click and on Space", async () => {
  const user = userEvent.setup();
  render(<Chip />);
  const chip = screen.getByRole("checkbox", { name: "Transcript 186" });
  expect(chip).not.toBeChecked();

  await user.click(chip);
  expect(chip).toBeChecked();

  await user.keyboard(" ");
  expect(chip).not.toBeChecked();
});

test("a big count is written with a thousands separator", () => {
  render(<FilterChip label="Transcript" count={4821} on={false} onChange={() => undefined} />);

  expect(screen.getByRole("checkbox", { name: "Transcript 4,821" })).toBeInTheDocument();
});
