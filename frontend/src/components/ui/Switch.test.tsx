import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { Switch } from "./Switch";

function Setting({ disabled = false }: { disabled?: boolean }) {
  const [on, setOn] = useState(false);
  return (
    <Switch checked={on} onChange={setOn} disabled={disabled}>
      Can start sessions
    </Switch>
  );
}

test("a switch is a switch named by its label, and click and Space flip it", async () => {
  const user = userEvent.setup();
  render(<Setting />);
  const toggle = screen.getByRole("switch", { name: "Can start sessions" });
  expect(toggle).not.toBeChecked();

  await user.click(toggle);
  expect(toggle).toBeChecked();

  toggle.focus();
  await user.keyboard(" ");
  expect(toggle).not.toBeChecked();
});

test("the state is a word beside the track, not only a colour, and not read twice", async () => {
  const user = userEvent.setup();
  render(<Setting />);

  expect(screen.getByText("Off")).toHaveAttribute("aria-hidden", "true");
  await user.click(screen.getByRole("switch"));
  expect(screen.getByText("On")).toBeInTheDocument();
  expect(screen.getByRole("switch")).toHaveAccessibleName("Can start sessions");
});

test("a disabled switch does not change", async () => {
  const user = userEvent.setup();
  render(<Setting disabled />);

  await user.click(screen.getByRole("switch"));

  expect(screen.getByRole("switch")).not.toBeChecked();
});

test("a switch with no visible label can be named with aria-label", () => {
  render(<Switch checked onChange={() => undefined} aria-label="Allow lan" />);

  expect(screen.getByRole("switch", { name: "Allow lan" })).toBeChecked();
});
