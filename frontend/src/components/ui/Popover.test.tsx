import { act, render, screen } from "@testing-library/react";
import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { Button } from "./Button";
import { Popover } from "./Popover";
import { Select } from "./Select";

function Host({ onOpenChange }: { onOpenChange?: (open: boolean) => void }) {
  return (
    <>
      <button>Before</button>
      <Popover
        trigger={(props) => (
          <Button {...props} aria-label="Move to">
            Move to…
          </Button>
        )}
        title="Move t-1042"
        hint="Esc closes"
        footer={<button>Apply</button>}
        onOpenChange={onOpenChange}
      >
        {({ close }) => (
          <>
            <button>Choice</button>
            <button onClick={close}>Done</button>
          </>
        )}
      </Popover>
      <button>After</button>
    </>
  );
}

test("the trigger says what it opens and whether it is open, and a click toggles the popover", async () => {
  const user = userEvent.setup();
  render(<Host />);
  const trigger = screen.getByRole("button", { name: "Move to" });
  expect(trigger).toHaveAttribute("aria-haspopup", "dialog");
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  expect(trigger).not.toHaveAttribute("aria-controls");

  await user.click(trigger);

  const dialog = screen.getByRole("dialog", { name: "Move t-1042" });
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  expect(trigger).toHaveAttribute("aria-controls", dialog.id);
  // Not modal: the page behind stays usable.
  expect(dialog).not.toHaveAttribute("aria-modal");
  expect(document.body.style.overflow).toBe("");
  expect(screen.getByText("Esc closes")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Apply" })).toBeInTheDocument();

  await user.click(trigger);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveAttribute("aria-expanded", "false");
});

test("focus moves into the popover, and Esc closes it and returns the focus to the trigger", async () => {
  const user = userEvent.setup();
  render(<Host />);
  const trigger = screen.getByRole("button", { name: "Move to" });
  await user.click(trigger);
  expect(screen.getByRole("button", { name: "Choice" })).toHaveFocus();

  await user.keyboard("{Escape}");

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

test("a click outside closes it and does not pull the focus back to the trigger", async () => {
  const user = userEvent.setup();
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Move to" }));

  await user.click(screen.getByRole("button", { name: "After" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
});

test("a click inside does not close it", async () => {
  const user = userEvent.setup();
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Move to" }));

  await user.click(screen.getByRole("dialog"));
  await user.click(screen.getByRole("button", { name: "Choice" }));

  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

test("the body's own action closes it through close() and returns the focus", async () => {
  const user = userEvent.setup();
  render(<Host />);
  const trigger = screen.getByRole("button", { name: "Move to" });
  await user.click(trigger);

  await user.click(screen.getByRole("button", { name: "Done" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

test("focus moving to another control closes it; Tab off its last control closes it and goes on after the trigger", async () => {
  const user = userEvent.setup();
  render(<Host />);
  const trigger = screen.getByRole("button", { name: "Move to" });
  await user.click(trigger);

  act(() => screen.getByRole("button", { name: "Before" }).focus());
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

  await user.click(trigger);
  await user.tab(); // Choice -> Done
  await user.tab(); // Done -> Apply
  await user.tab(); // off the end
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
});

test("it reports every open and close, and can be controlled from outside", async () => {
  const user = userEvent.setup();
  const onOpenChange = vi.fn();
  render(<Host onOpenChange={onOpenChange} />);

  await user.click(screen.getByRole("button", { name: "Move to" }));
  await user.keyboard("{Escape}");

  expect(onOpenChange.mock.calls).toEqual([[true], [false]]);
});

test("a controlled popover follows `open` and only asks to change", async () => {
  const user = userEvent.setup();
  const onOpenChange = vi.fn();
  render(
    <Popover
      open={false}
      onOpenChange={onOpenChange}
      title="Filter"
      trigger={(props) => <button {...props}>Filter</button>}
    >
      <p>Body</p>
    </Popover>,
  );

  await user.click(screen.getByRole("button", { name: "Filter" }));

  expect(onOpenChange).toHaveBeenCalledWith(true);
  expect(screen.queryByText("Body")).not.toBeInTheDocument();
});

function Filters({ onChange = () => undefined }: { onChange?: (value: string) => void }) {
  return (
    <Popover trigger={(props) => <Button {...props}>Filters</Button>} title="Filters">
      <Select
        label="Project"
        value="a"
        onChange={onChange}
        options={[
          { value: "a", label: "alpha" },
          { value: "b", label: "beta" },
        ]}
      />
      <Popover trigger={(props) => <Button {...props}>More</Button>} title="More filters">
        <button>Inner action</button>
      </Popover>
    </Popover>
  );
}

test("a Select inside a popover opens, chooses, and leaves the popover open", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Filters onChange={onChange} />);
  await user.click(screen.getByRole("button", { name: "Filters" }));

  await user.click(screen.getByRole("button", { name: /Project/ }));
  expect(screen.getByRole("listbox")).toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Filters" })).toBeInTheDocument();

  await user.click(screen.getByRole("option", { name: "beta" }));
  expect(onChange).toHaveBeenCalledWith("b");
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Filters" })).toBeInTheDocument();
});

test("a popover inside a popover: clicking in the inner one keeps both, Esc closes only the inner one", async () => {
  const user = userEvent.setup();
  render(<Filters />);
  await user.click(screen.getByRole("button", { name: "Filters" }));
  await user.click(screen.getByRole("button", { name: "More" }));
  expect(screen.getByRole("dialog", { name: "More filters" })).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Inner action" }));
  expect(screen.getByRole("dialog", { name: "More filters" })).toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Filters" })).toBeInTheDocument();

  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "More filters" })).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Filters" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "More" })).toHaveFocus();
});

test("Tab out of a Select inside a popover closes the Select only and carries on inside the popover", async () => {
  const user = userEvent.setup();
  render(<Filters />);
  await user.click(screen.getByRole("button", { name: "Filters" }));
  await user.click(screen.getByRole("button", { name: /Project/ }));

  await user.tab();

  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "Filters" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "More" })).toHaveFocus();
});

test("a press outside both still closes both", async () => {
  const user = userEvent.setup();
  render(
    <>
      <Filters />
      <button>Elsewhere</button>
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Filters" }));
  await user.click(screen.getByRole("button", { name: "More" }));

  await user.click(screen.getByRole("button", { name: "Elsewhere" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("scrolling inside the popover's own body does not re-place it; scrolling the page does", async () => {
  const user = userEvent.setup();
  render(<Host />);
  const trigger = screen.getByRole("button", { name: "Move to" });
  const rect = (top: number) => ({ top, bottom: top + 20, left: 10, right: 110, width: 100, height: 20, x: 10, y: top, toJSON: () => ({}) });
  let top = 100;
  trigger.getBoundingClientRect = () => rect(top);
  await user.click(trigger);
  const panel = screen.getByRole("dialog");
  const placed = panel.style.top;

  top = 300;
  act(() => {
    document.querySelector(".ui-popover-body")?.dispatchEvent(new Event("scroll"));
  });
  expect(panel.style.top).toBe(placed);

  act(() => {
    window.dispatchEvent(new Event("scroll"));
  });
  expect(panel.style.top).not.toBe(placed);
});

test("a popover whose trigger has been removed closes instead of jumping to a corner", async () => {
  const user = userEvent.setup();
  function Gone() {
    const [show, setShow] = useState(true);
    return (
      <>
        <button onClick={() => setShow(false)}>Remove trigger</button>
        <Popover trigger={(props) => (show ? <button {...props}>Anchor</button> : null)} title="Anchored">
          <p>Body</p>
        </Popover>
      </>
    );
  }
  render(<Gone />);
  await user.click(screen.getByRole("button", { name: "Anchor" }));
  expect(screen.getByRole("dialog")).toBeInTheDocument();

  // The popover's own outside-press rule would close it too, so remove the trigger from the code side.
  act(() => screen.getByRole("button", { name: "Remove trigger" }).click());

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});
