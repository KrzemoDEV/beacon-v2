import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { ChoiceGroup, ChoiceRow } from "./ChoiceRow";

function Statuses({ initial = null }: { initial?: string | null }) {
  const [value, setValue] = useState<string | null>(initial);
  return (
    <>
      <button>Before</button>
      <ChoiceGroup label="Move to" value={value} onChange={setValue}>
        <ChoiceRow value="in_progress" tone="working" label="In progress" mark="now" description="A session works on it" />
        <ChoiceRow value="blocked" tone="waiting" label="Blocked" description="It cannot go on" />
        <ChoiceRow value="done" tone="done" label="Done" description="Accepted" />
      </ChoiceGroup>
      <button>After</button>
    </>
  );
}

test("the rows are radios in a named radiogroup; the label, description and the 'now' mark are words", () => {
  render(<Statuses />);

  expect(screen.getByRole("radiogroup", { name: "Move to" })).toBeInTheDocument();
  expect(screen.getAllByRole("radio")).toHaveLength(3);
  expect(screen.getByRole("radio", { name: /In progress · now/ })).toHaveAccessibleName(/A session works on it/);
});

test("clicking a row chooses it: aria-checked moves", async () => {
  const user = userEvent.setup();
  render(<Statuses />);

  await user.click(screen.getByRole("radio", { name: /Blocked/ }));

  expect(screen.getByRole("radio", { name: /Blocked/ })).toBeChecked();
  expect(screen.getByRole("radio", { name: /Done/ })).not.toBeChecked();
});

test("with nothing chosen Tab lands on the first row once; the arrow keys move and choose, wrapping", async () => {
  const user = userEvent.setup();
  render(<Statuses />);

  await user.tab(); // Before
  await user.tab();
  expect(screen.getByRole("radio", { name: /In progress/ })).toHaveFocus();

  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("radio", { name: /Blocked/ })).toBeChecked();
  expect(screen.getByRole("radio", { name: /Blocked/ })).toHaveFocus();

  await user.keyboard("{End}");
  expect(screen.getByRole("radio", { name: /Done/ })).toBeChecked();
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("radio", { name: /In progress/ })).toBeChecked();
  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("radio", { name: /Done/ })).toHaveFocus();

  await user.tab();
  expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
});

test("Tab enters the group at the chosen row", async () => {
  const user = userEvent.setup();
  render(<Statuses initial="blocked" />);

  await user.tab();
  await user.tab();

  expect(screen.getByRole("radio", { name: /Blocked/ })).toHaveFocus();
});

test("a row used as a menu item is a menuitem without a radio state and runs onSelect", async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  render(<ChoiceRow role="menuitem" label="Add to billing-api" description="Billing API" onSelect={onSelect} />);

  const item = screen.getByRole("menuitem", { name: /Add to billing-api/ });
  expect(item).not.toHaveAttribute("aria-checked");
  await user.click(item);

  expect(onSelect).toHaveBeenCalledTimes(1);
});

test("a disabled row stays in the tree and does nothing", async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  render(<ChoiceRow role="menuitem" label="Archive" disabled onSelect={onSelect} />);

  await user.click(screen.getByRole("menuitem", { name: "Archive" }));

  expect(screen.getByRole("menuitem", { name: "Archive" })).toHaveAttribute("aria-disabled", "true");
  expect(onSelect).not.toHaveBeenCalled();
});

test("arrow keys choose through the group's onChange and do not fire a row's onSelect", async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  function Host() {
    const [value, setValue] = useState<string | null>("a");
    return (
      <ChoiceGroup label="Pick" value={value} onChange={setValue}>
        <ChoiceRow value="a" label="Alpha" />
        <ChoiceRow value="b" label="Beta" onSelect={onSelect} />
      </ChoiceGroup>
    );
  }
  render(<Host />);
  screen.getByRole("radio", { name: "Alpha" }).focus();

  await user.keyboard("{ArrowDown}");

  expect(screen.getByRole("radio", { name: "Beta" })).toBeChecked();
  expect(onSelect).not.toHaveBeenCalled();
});

test("a disabled row is skipped by Tab and the arrows, and a chosen disabled row does not make the group unreachable", async () => {
  const user = userEvent.setup();
  render(
    <>
      <button>Before</button>
      <ChoiceGroup label="Pick" value="a" onChange={() => undefined}>
        <ChoiceRow value="a" label="Alpha" disabled />
        <ChoiceRow value="b" label="Beta" />
        <ChoiceRow value="c" label="Gamma" />
      </ChoiceGroup>
    </>,
  );

  await user.tab();
  await user.tab();
  expect(screen.getByRole("radio", { name: "Beta" })).toHaveFocus();

  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("radio", { name: "Gamma" })).toHaveFocus();
});

test("from a disabled row (clicked into) the arrows still move on", async () => {
  const user = userEvent.setup();
  render(
    <ChoiceGroup label="Pick" value="b" onChange={() => undefined}>
      <ChoiceRow value="a" label="Alpha" disabled />
      <ChoiceRow value="b" label="Beta" />
    </ChoiceGroup>,
  );
  screen.getByRole("radio", { name: "Alpha" }).focus();

  await user.keyboard("{ArrowDown}");

  expect(screen.getByRole("radio", { name: "Beta" })).toHaveFocus();
});
