import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { vi } from "vitest";
import { SegmentedTabs, type SegmentedItem } from "./SegmentedTabs";

const ITEMS: SegmentedItem[] = [
  { value: "all", label: "All", count: 9 },
  { value: "working", label: "Working", count: 3, tone: "working" },
  { value: "waiting", label: "Waiting", count: 2, tone: "waiting" },
];

// The tabs are controlled: this is the smallest parent that owns the value.
function Filter({ onChange = () => undefined }: { onChange?: (value: string) => void }) {
  const [value, setValue] = useState("all");
  return (
    <SegmentedTabs
      label="Session status"
      items={ITEMS}
      value={value}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

test("the segments are a named radio group with the chosen one checked, and no tab semantics", () => {
  render(<Filter />);

  expect(screen.getByRole("radiogroup", { name: "Session status" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "All 9" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "Waiting 2" })).not.toBeChecked();
  // A filter has no panel of its own: nothing to promise with tab roles.
  expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
});

test("a click chooses a segment and reports its value", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter onChange={onChange} />);

  await user.click(screen.getByRole("radio", { name: "Working 3" }));

  expect(onChange).toHaveBeenCalledExactlyOnceWith("working");
  expect(screen.getByRole("radio", { name: "Working 3" })).toBeChecked();
});

test("Tab enters the group once, at the chosen segment", async () => {
  const user = userEvent.setup();
  render(<Filter />);

  await user.tab();

  expect(screen.getByRole("radio", { name: "All 9" })).toHaveFocus();
  expect(screen.getByRole("radio", { name: "Working 3" })).toHaveAttribute("tabindex", "-1");
});

test("the arrow keys move the choice and the focus, wrapping at the ends", async () => {
  const user = userEvent.setup();
  render(<Filter />);
  await user.tab();

  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("radio", { name: "Working 3" })).toHaveFocus();
  expect(screen.getByRole("radio", { name: "Working 3" })).toBeChecked();

  await user.keyboard("{ArrowLeft}{ArrowLeft}");
  expect(screen.getByRole("radio", { name: "Waiting 2" })).toHaveFocus();

  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("radio", { name: "All 9" })).toHaveFocus();
});

test("Home and End jump to the first and the last segment", async () => {
  const user = userEvent.setup();
  render(<Filter />);
  await user.tab();

  await user.keyboard("{End}");
  expect(screen.getByRole("radio", { name: "Waiting 2" })).toBeChecked();

  await user.keyboard("{Home}");
  expect(screen.getByRole("radio", { name: "All 9" })).toBeChecked();
});

test("when no segment matches the value, the first one is still reachable by keyboard", async () => {
  const user = userEvent.setup();
  render(<SegmentedTabs label="Filter" items={ITEMS} value="gone" onChange={() => undefined} />);

  await user.tab();

  expect(screen.getByRole("radio", { name: "All 9" })).toHaveFocus();
});

test("the down and up arrows work too, as in any radio group", async () => {
  const user = userEvent.setup();
  render(<Filter />);
  await user.tab();

  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("radio", { name: "Working 3" })).toBeChecked();

  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("radio", { name: "All 9" })).toBeChecked();
});

test("Alt + arrow is left to the browser (back and forward)", async () => {
  const user = userEvent.setup();
  render(<Filter />);
  await user.tab();

  await user.keyboard("{Alt>}{ArrowRight}{/Alt}");

  expect(screen.getByRole("radio", { name: "All 9" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "All 9" })).toHaveFocus();
});

test("a big count is written with a thousands separator", () => {
  render(<SegmentedTabs label="Status" items={[{ value: "all", label: "All", count: 4821 }]} value="all" onChange={() => undefined} />);

  expect(screen.getByRole("radio", { name: "All 4,821" })).toBeInTheDocument();
});
