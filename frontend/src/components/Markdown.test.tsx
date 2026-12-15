import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { parseMarkdown } from "../eventText";
import { Markdown } from "./Markdown";

const ACCEPTANCE = "- [ ] tests pass\n- [x] docs updated\n- not a task";

test("task-list items are read-only checkboxes named by their text", () => {
  render(<Markdown blocks={parseMarkdown(ACCEPTANCE)} />);

  const open = screen.getByRole("checkbox", { name: "tests pass" });
  const done = screen.getByRole("checkbox", { name: "docs updated" });
  expect(open).not.toBeChecked();
  expect(done).toBeChecked();
  // Read-only unless the page says what a click does.
  expect(open).toBeDisabled();
  expect(done).toBeDisabled();
  // The plain item next to them is just text.
  expect(screen.getAllByRole("checkbox")).toHaveLength(2);
  expect(screen.getByText("not a task")).toBeInTheDocument();
});

test("with onToggle a click reports the criterion's number", async () => {
  const user = userEvent.setup();
  const onToggle = vi.fn();
  render(<Markdown blocks={parseMarkdown(ACCEPTANCE)} onToggle={onToggle} />);

  await user.click(screen.getByRole("checkbox", { name: "docs updated" }));

  expect(onToggle).toHaveBeenCalledExactlyOnceWith(2);
});

test("ticked says which criteria are met, whatever the text's own boxes say", () => {
  render(<Markdown blocks={parseMarkdown(ACCEPTANCE)} ticked={new Set([1])} />);

  expect(screen.getByRole("checkbox", { name: "tests pass" })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "docs updated" })).not.toBeChecked();
});

test("a task item's text is still text: no markup, no link", () => {
  render(<Markdown blocks={parseMarkdown("- [ ] <b>x</b> see [docs](javascript:void)")} />);

  expect(screen.getByRole("checkbox", { name: "<b>x</b> see docs" })).toBeInTheDocument();
  expect(document.querySelector("b, a")).toBeNull();
});
