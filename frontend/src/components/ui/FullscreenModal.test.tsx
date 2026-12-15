import { act, render, screen } from "@testing-library/react";
import { SearchField } from "./SearchField";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { BottomSheet } from "./BottomSheet";
import { Button } from "./Button";
import { FullscreenModal } from "./FullscreenModal";
import { Popover } from "./Popover";

afterEach(() => vi.unstubAllGlobals());

function NewTask({
  dirty = false,
  confirmDiscard,
  onCreate = () => undefined,
  disabled = false,
}: {
  dirty?: boolean;
  confirmDiscard?: () => boolean | Promise<boolean>;
  onCreate?: () => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>New task</button>
      <FullscreenModal
        open={open}
        title="New task"
        subtitle="billing-api · queued until a session takes it"
        onCancel={() => setOpen(false)}
        dirty={dirty}
        confirmDiscard={confirmDiscard}
        shortcutHint="Ctrl / ⌘ + Enter creates"
        primary={{ label: "Create task", shortLabel: "Create", onClick: onCreate, disabled }}
        aside={<p>Assignment</p>}
      >
        <label>
          Title
          <input />
        </label>
        <label>
          Brief
          <textarea />
        </label>
        <Popover trigger={(props) => <Button {...props}>Pick</Button>} title="Pick one">
          <input aria-label="Filter" />
        </Popover>
      </FullscreenModal>
    </>
  );
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "New task" }));
}

test("it is a modal dialog named by its title with the subtitle, the primary action and the aside", async () => {
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);

  const dialog = screen.getByRole("dialog", { name: "New task" });
  expect(dialog).toHaveAttribute("aria-modal", "true");
  expect(screen.getByText("billing-api · queued until a session takes it")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create task" })).toBeInTheDocument();
  expect(screen.getByText("Assignment")).toBeInTheDocument();
  expect(screen.getByText("Ctrl / ⌘ + Enter creates")).toBeInTheDocument();
});

test("focus goes to the first field of the form, the page does not scroll, and Cancel returns the focus to the opener", async () => {
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);

  expect(screen.getByRole("textbox", { name: "Title" })).toHaveFocus();
  expect(document.body.style.overflow).toBe("hidden");

  await user.click(screen.getByRole("button", { name: "Cancel" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(document.body.style.overflow).toBe("");
  expect(screen.getByRole("button", { name: "New task" })).toHaveFocus();
});

test("Esc cancels", async () => {
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);

  await user.keyboard("{Escape}");

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("Ctrl+Enter and ⌘+Enter run the primary action from a text area; plain Enter does not", async () => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  render(<NewTask onCreate={onCreate} />);
  await open(user);
  await user.click(screen.getByRole("textbox", { name: "Brief" }));

  await user.keyboard("{Enter}");
  expect(onCreate).not.toHaveBeenCalled();
  await user.keyboard("{Control>}{Enter}{/Control}");
  await user.keyboard("{Meta>}{Enter}{/Meta}");

  expect(onCreate).toHaveBeenCalledTimes(2);
});

test("a disabled primary action is also disabled for the shortcut", async () => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  render(<NewTask onCreate={onCreate} disabled />);
  await open(user);

  await user.keyboard("{Control>}{Enter}{/Control}");

  expect(onCreate).not.toHaveBeenCalled();
});

test("a dirty form asks before Esc, Cancel and Close cancel it, and stays open when the answer is no", async () => {
  const user = userEvent.setup();
  const confirmDiscard = vi.fn(() => false);
  render(<NewTask dirty confirmDiscard={confirmDiscard} />);
  await open(user);

  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(confirmDiscard).toHaveBeenCalledTimes(3);
  expect(screen.getByRole("dialog")).toBeInTheDocument();

  confirmDiscard.mockReturnValue(true);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("the question may be answered later (a confirmation of its own)", async () => {
  const user = userEvent.setup();
  render(<NewTask dirty confirmDiscard={() => Promise.resolve(true)} />);
  await open(user);

  await user.keyboard("{Escape}");

  expect(await screen.findByRole("button", { name: "New task" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("a clean form is cancelled without asking", async () => {
  const user = userEvent.setup();
  const confirmDiscard = vi.fn(() => false);
  render(<NewTask dirty={false} confirmDiscard={confirmDiscard} />);
  await open(user);

  await user.keyboard("{Escape}");

  expect(confirmDiscard).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("Esc closes a popover opened over the modal first, and only the next Esc cancels the modal", async () => {
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);
  await user.click(screen.getByRole("button", { name: "Pick" }));
  expect(screen.getByRole("dialog", { name: "Pick one" })).toBeInTheDocument();

  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Pick one" })).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "New task" })).toBeInTheDocument();

  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("Ctrl+Enter typed in a popover over the modal does not run the modal's action", async () => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  render(<NewTask onCreate={onCreate} />);
  await open(user);
  await user.click(screen.getByRole("button", { name: "Pick" }));

  await user.keyboard("{Control>}{Enter}{/Control}");

  expect(onCreate).not.toHaveBeenCalled();
});

test("Tab stays inside the modal", async () => {
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);

  // Title, Brief, Pick, Create task / Cancel / the X are all inside; going round never reaches the opener.
  for (let i = 0; i < 12; i += 1) {
    await user.tab();
    expect(screen.getByRole("dialog", { name: "New task" })).toContainElement(document.activeElement as HTMLElement);
  }
});

test("on a phone the X is the Cancel, the bar has the short primary label and no shortcut hint", async () => {
  stubViewport(true);
  const user = userEvent.setup();
  render(<NewTask />);
  await open(user);

  expect(screen.getByRole("button", { name: "Create" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Create task" })).not.toBeInTheDocument();
  expect(screen.queryByText("Ctrl / ⌘ + Enter creates")).not.toBeInTheDocument();
  // One button called Cancel: the X.
  expect(screen.getAllByRole("button", { name: "Cancel" })).toHaveLength(1);

  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("a loading primary action ignores clicks and the shortcut", async () => {
  const user = userEvent.setup();
  const onClick = vi.fn();
  render(
    <FullscreenModal open title="Saving" onCancel={() => undefined} primary={{ label: "Save", onClick, loading: true }}>
      <input aria-label="Name" />
    </FullscreenModal>,
  );

  await user.click(screen.getByRole("button", { name: "Save" }));
  await user.keyboard("{Control>}{Enter}{/Control}");

  expect(onClick).not.toHaveBeenCalled();
});

test("a second cancel while the first question is still open does not ask again", async () => {
  const user = userEvent.setup();
  let answer: (go: boolean) => void = () => undefined;
  const confirmDiscard = vi.fn(() => new Promise<boolean>((resolve) => (answer = resolve)));
  render(<NewTask dirty confirmDiscard={confirmDiscard} />);
  await open(user);

  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Cancel" }));

  expect(confirmDiscard).toHaveBeenCalledTimes(1);
  await act(async () => answer(false));
  // Answered: the next cancel asks again.
  await user.keyboard("{Escape}");
  expect(confirmDiscard).toHaveBeenCalledTimes(2);
});

test("a late answer after the parent closed the modal does not cancel a second time", async () => {
  const user = userEvent.setup();
  let answer: (go: boolean) => void = () => undefined;
  const onCancel = vi.fn();
  function Host() {
    const [open, setOpen] = useState(true);
    return (
      <>
        <button onClick={() => setOpen(false)}>Close from outside</button>
        <FullscreenModal
          open={open}
          title="Edit"
          onCancel={onCancel}
          dirty
          confirmDiscard={() => new Promise<boolean>((resolve) => (answer = resolve))}
          primary={{ label: "Save", onClick: () => undefined }}
        >
          <input aria-label="Name" />
        </FullscreenModal>
      </>
    );
  }
  render(<Host />);
  await user.keyboard("{Escape}");

  act(() => screen.getByRole("button", { name: "Close from outside", hidden: true }).click());
  await act(async () => answer(true));

  expect(onCancel).not.toHaveBeenCalled();
});

test("a held Ctrl+Enter runs the primary action once", async () => {
  const user = userEvent.setup();
  const onCreate = vi.fn();
  render(<NewTask onCreate={onCreate} />);
  await open(user);

  await user.keyboard("{Control>}{Enter>4/}{/Control}");

  expect(onCreate).toHaveBeenCalledTimes(1);
});

test("the page's search shortcut does not reach behind an open modal", async () => {
  const user = userEvent.setup();
  render(
    <>
      <SearchField label="Search page" value="" onChange={() => undefined} shortcut="/" />
      <NewTask />
    </>,
  );
  await open(user);
  screen.getByRole("button", { name: "Create task" }).focus();

  await user.keyboard("/");

  expect(screen.getByRole("searchbox", { name: "Search page" })).not.toHaveFocus();
});

test("Tab goes back into the modal when the focused field has been removed from under it", async () => {
  const user = userEvent.setup();
  function Rows() {
    const [rows, setRows] = useState(["one", "two"]);
    return (
      <FullscreenModal open title="Rows" onCancel={() => undefined} primary={{ label: "Save", onClick: () => undefined }}>
        {rows.map((row) => (
          <button key={row} onClick={() => setRows(rows.filter((r) => r !== row))}>
            Delete {row}
          </button>
        ))}
      </FullscreenModal>
    );
  }
  render(
    <>
      <button>Page behind</button>
      <Rows />
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Delete one" }));
  expect(document.body).toHaveFocus();

  await user.tab();

  expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
});

test("while it is open the app behind is inert and scrolling is locked, and a sheet over it keeps both until it is the last to go", async () => {
  const user = userEvent.setup();
  function Both() {
    const [sheet, setSheet] = useState(false);
    return (
      <FullscreenModal open title="Edit" onCancel={() => undefined} primary={{ label: "Save", onClick: () => undefined }}>
        <button onClick={() => setSheet(true)}>Pick</button>
        <BottomSheet open={sheet} onClose={() => setSheet(false)} title="Picker">
          <button>Option</button>
        </BottomSheet>
      </FullscreenModal>
    );
  }
  const { container } = render(<Both />);
  expect(container).toHaveAttribute("inert");

  await user.click(screen.getByRole("button", { name: "Pick" }));
  expect(screen.getByRole("dialog", { name: "Edit" })).toHaveAttribute("inert");
  expect(screen.getByRole("dialog", { name: "Picker" })).not.toHaveAttribute("inert");

  await user.keyboard("{Escape}");
  expect(screen.getByRole("dialog", { name: "Edit" })).not.toHaveAttribute("inert");
  expect(document.body.style.overflow).toBe("hidden");
  expect(container).toHaveAttribute("inert");
});

test("a modal that only shows something has a secondary Done, no Cancel, and the X still closes it", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  render(
    <FullscreenModal open title="Add machine" onCancel={onClose} hideCancel primary={{ label: "Done", variant: "secondary", onClick: onClose }}>
      <p>Run this command</p>
    </FullscreenModal>,
  );

  expect(screen.getByRole("button", { name: "Done" })).toHaveAttribute("data-variant", "secondary");
  expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Close" }));

  expect(onClose).toHaveBeenCalledOnce();
});

test("the primary action is the signal-yellow one unless it says otherwise", () => {
  render(
    <FullscreenModal open title="New task" onCancel={() => undefined} primary={{ label: "Create task", onClick: () => undefined }}>
      <p>Form</p>
    </FullscreenModal>,
  );

  expect(screen.getByRole("button", { name: "Create task" })).toHaveAttribute("data-variant", "primary");
});

test("on a phone the X of a modal without Cancel is named Close, not Cancel", () => {
  stubViewport(true);
  render(
    <FullscreenModal open title="Add machine" onCancel={() => undefined} hideCancel primary={{ label: "Done", onClick: () => undefined }}>
      <p>Run this command</p>
    </FullscreenModal>,
  );

  expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
});
