import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { Select, type SelectItem } from "./Select";

afterEach(() => vi.unstubAllGlobals());

const PROJECTS: SelectItem[] = [
  { value: "", label: "All projects", meta: "every project", count: 3 },
  { value: "billing-api", label: "billing-api", meta: "Billing API", count: 2, group: "With proposals" },
  { value: "field-app", label: "field-app", meta: "Field App", count: 1, group: "With proposals" },
  { value: "admin-portal", label: "admin-portal", meta: "Admin portal", group: "Nothing waiting" },
  { value: "docs-site", label: "docs-site", meta: "Docs site", group: "Nothing waiting" },
  { value: "old-sync", label: "ledger-sync", meta: "archived", group: "Nothing waiting", disabled: true },
];

function Filter({
  options = PROJECTS,
  searchable,
  onChange = () => undefined,
}: {
  options?: SelectItem[];
  searchable?: boolean;
  onChange?: (value: string) => void;
}) {
  const [value, setValue] = useState("");
  return (
    <>
      <Select
        label="Project"
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange(next);
        }}
        options={options}
        searchable={searchable}
        footer="5 projects · type to filter"
      />
      <button>After</button>
    </>
  );
}

test("the trigger reads 'label value count' and announces a listbox", () => {
  render(<Filter />);

  const trigger = screen.getByRole("button", { name: /Project.*All projects.*3/ });
  expect(trigger).toHaveAttribute("aria-haspopup", "listbox");
  expect(trigger).toHaveAttribute("aria-expanded", "false");
});

test("opening shows a named listbox whose options say which one is selected, with their meta and count", async () => {
  const user = userEvent.setup();
  render(<Filter searchable={false} />);
  const trigger = screen.getByRole("button", { name: /Project/ });

  await user.click(trigger);

  const list = screen.getByRole("listbox", { name: "Project" });
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  expect(trigger).toHaveAttribute("aria-controls", list.id);
  expect(within(list).getByRole("option", { name: /All projects/ })).toHaveAttribute("aria-selected", "true");
  expect(within(list).getByRole("option", { name: /billing-api/ })).toHaveAttribute("aria-selected", "false");
  expect(within(list).getByRole("option", { name: /billing-api.*Billing API.*2/ })).toBeInTheDocument();
  expect(screen.getByText("5 projects · type to filter")).toBeInTheDocument();
});

test("groups are named, and the list holds the focus when there is no search field", async () => {
  const user = userEvent.setup();
  render(<Filter searchable={false} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  expect(screen.getByRole("group", { name: "With proposals" })).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "Nothing waiting" })).toBeInTheDocument();
  expect(screen.getByRole("listbox")).toHaveFocus();
  // The highlighted option is the selected one to begin with.
  expect(screen.getByRole("listbox")).toHaveAttribute(
    "aria-activedescendant",
    screen.getByRole("option", { name: /All projects/ }).id,
  );
});

test("arrow keys move the highlight (wrapping, skipping a disabled option), Home and End jump, Enter chooses", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter searchable={false} onChange={onChange} />);
  const trigger = screen.getByRole("button", { name: /Project/ });
  await user.click(trigger);
  const list = screen.getByRole("listbox");
  const active = () => list.getAttribute("aria-activedescendant");
  const id = (name: RegExp) => screen.getByRole("option", { name }).id;

  await user.keyboard("{ArrowDown}");
  expect(active()).toBe(id(/billing-api/));
  await user.keyboard("{End}");
  expect(active()).toBe(id(/docs-site/)); // ledger-sync is disabled
  await user.keyboard("{ArrowDown}");
  expect(active()).toBe(id(/All projects/));
  await user.keyboard("{ArrowUp}");
  expect(active()).toBe(id(/docs-site/));
  await user.keyboard("{Home}");
  expect(active()).toBe(id(/All projects/));

  await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");

  expect(onChange).toHaveBeenCalledWith("field-app");
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  // The choice shows on the trigger and the focus is back on it.
  expect(screen.getByRole("button", { name: /Project.*field-app.*1/ })).toHaveFocus();
});

test("Space chooses the highlighted option when there is no search field", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter searchable={false} onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  await user.keyboard("{ArrowDown} ");

  expect(onChange).toHaveBeenCalledWith("billing-api");
});

test("typing letters on the list jumps to the option that starts with them", async () => {
  const user = userEvent.setup();
  render(<Filter searchable={false} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));
  const list = screen.getByRole("listbox");

  await user.keyboard("fi");
  expect(list).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: /field-app/ }).id);
});

test("clicking an option chooses it", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  await user.click(screen.getByRole("option", { name: /docs-site/ }));

  expect(onChange).toHaveBeenCalledWith("docs-site");
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
});

test("a disabled option cannot be chosen", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  await user.click(screen.getByRole("option", { name: /ledger-sync/ }));

  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole("listbox")).toBeInTheDocument();
});

test("Esc closes the list without choosing and returns the focus to the trigger", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter onChange={onChange} />);
  const trigger = screen.getByRole("button", { name: /Project/ });
  await user.click(trigger);

  await user.keyboard("{ArrowDown}{Escape}");

  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(onChange).not.toHaveBeenCalled();
  expect(trigger).toHaveFocus();
});

test("the Down arrow on the trigger opens the list", async () => {
  const user = userEvent.setup();
  render(<Filter />);
  await user.tab();

  await user.keyboard("{ArrowDown}");

  expect(screen.getByRole("listbox", { name: "Project" })).toBeInTheDocument();
});

test("with many options a search field takes the focus and filters by label and meta", async () => {
  const user = userEvent.setup();
  render(<Filter searchable />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  const search = screen.getByRole("combobox", { name: "Search project" });
  expect(search).toHaveFocus();
  expect(search).toHaveAttribute("aria-controls", screen.getByRole("listbox").id);

  await user.keyboard("portal");

  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([expect.stringContaining("admin-portal")]);
  // The highlight follows the filter, and Enter chooses what is left.
  expect(search).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: /admin-portal/ }).id);
  await user.keyboard("{Enter}");
  expect(screen.getByRole("button", { name: /Project.*admin-portal/ })).toBeInTheDocument();
});

test("in the search field Space is a letter, and an empty result says so", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter searchable onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  await user.keyboard("zz zz");

  expect(onChange).not.toHaveBeenCalled();
  expect(screen.queryAllByRole("option")).toHaveLength(0);
  expect(screen.getByRole("status")).toHaveTextContent("Nothing matches “zz zz”.");
});

test("in the search field the arrow keys move the highlight while the focus stays", async () => {
  const user = userEvent.setup();
  render(<Filter searchable />);
  await user.click(screen.getByRole("button", { name: /Project/ }));
  const search = screen.getByRole("combobox");

  await user.keyboard("{ArrowDown}");

  expect(search).toHaveFocus();
  expect(search).toHaveAttribute("aria-activedescendant", screen.getByRole("option", { name: /billing-api/ }).id);
});

test("a tone puts a lamp in front of the value on the trigger and the options", async () => {
  const user = userEvent.setup();
  render(
    <Select
      label="Status"
      value="waiting"
      onChange={() => undefined}
      options={[
        { value: "any", label: "Any status" },
        { value: "waiting", label: "Needs you", tone: "waiting", count: 2 },
      ]}
    />,
  );

  const trigger = screen.getByRole("button", { name: /Needs you/ });
  expect(trigger).toHaveAttribute("data-tone", "waiting");
  await user.click(trigger);
  expect(screen.getByRole("option", { name: /Needs you/ })).toHaveAttribute("data-tone", "waiting");
  expect(screen.getByRole("option", { name: "Any status" })).toHaveAttribute("data-tone", "none");
});

test("on a phone the list opens as a bottom sheet, the list takes the focus and a choice closes it", async () => {
  stubViewport(true);
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter searchable onChange={onChange} />);
  const trigger = screen.getByRole("button", { name: /Project/ });

  await user.click(trigger);

  expect(screen.getByRole("dialog", { name: "Project" })).toHaveAttribute("aria-modal", "true");
  // The keyboard would cover the list: the list has the focus, the search field is one tap away.
  expect(screen.getByRole("listbox")).toHaveFocus();
  expect(screen.getByRole("combobox", { name: "Search project" })).not.toHaveFocus();

  await user.click(screen.getByRole("option", { name: /field-app/ }));

  expect(onChange).toHaveBeenCalledWith("field-app");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

test("hovering options never scrolls the list; only the keyboard does", async () => {
  const user = userEvent.setup();
  const scrollIntoView = vi.fn();
  Element.prototype.scrollIntoView = scrollIntoView;
  try {
    render(<Filter searchable={false} />);
    await user.click(screen.getByRole("button", { name: /Project/ }));
    scrollIntoView.mockClear();

    await user.hover(screen.getByRole("option", { name: /billing-api/ }));
    await user.hover(screen.getByRole("option", { name: /field-app/ }));
    expect(scrollIntoView).not.toHaveBeenCalled();

    await user.keyboard("{ArrowDown}");
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
  } finally {
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  }
});

test("Enter that confirms an IME composition does not choose an option", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filter searchable onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: /Project/ }));

  fireEvent.keyDown(screen.getByRole("combobox"), { key: "Enter", isComposing: true });

  expect(onChange).not.toHaveBeenCalled();
});

test("a disabled select cannot be opened", async () => {
  const user = userEvent.setup();
  render(<Select label="Machine" value="" onChange={() => undefined} options={PROJECTS} disabled />);
  const button = screen.getByRole("button", { name: /Machine/ });

  await user.click(button);

  expect(button).toBeDisabled();
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
});

test("a stacked select shows its label above the button, which is still named label and value", () => {
  render(<Select label="Machine" value="billing-api" onChange={() => undefined} options={PROJECTS} stacked />);

  const button = screen.getByRole("button", { name: /Machine.*billing-api/ });
  const label = screen.getByText("Machine", { selector: "[aria-hidden='true']" });
  expect(label.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
