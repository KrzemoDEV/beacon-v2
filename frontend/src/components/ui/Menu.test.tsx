import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { Menu, MenuItem, useMenuClose } from "./Menu";

afterEach(() => vi.unstubAllGlobals());

function Actions({ onCopy = () => undefined, onQuarantine = () => undefined }: { onCopy?: () => void; onQuarantine?: () => void }) {
  return (
    <>
      <Menu label="More actions">
        <MenuItem label="Copy ID" onSelect={onCopy} />
        <MenuItem label="Quarantine ledger" destructive onSelect={onQuarantine} />
        <MenuItem label="Archive" disabled onSelect={() => undefined} />
        <MenuItem label="Rename" onSelect={() => undefined} />
      </Menu>
      <button>After</button>
    </>
  );
}

test("the button announces a menu, opens it, and the items are menuitems", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  const button = screen.getByRole("button", { name: "More actions" });
  expect(button).toHaveAttribute("aria-haspopup", "menu");
  expect(button).toHaveAttribute("aria-expanded", "false");

  await user.click(button);

  const menu = screen.getByRole("menu", { name: "More actions" });
  expect(button).toHaveAttribute("aria-expanded", "true");
  expect(button).toHaveAttribute("aria-controls", menu.id);
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
    "Copy ID",
    "Quarantine ledger",
    "Archive",
    "Rename",
  ]);
  // The first item has the focus, so the arrow keys work at once.
  expect(screen.getByRole("menuitem", { name: "Copy ID" })).toHaveFocus();
});

test("the arrow keys move between the items, wrap, skip a disabled one; Home and End jump", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("menuitem", { name: "Quarantine ledger" })).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("menuitem", { name: "Rename" })).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("menuitem", { name: "Copy ID" })).toHaveFocus();
  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("menuitem", { name: "Rename" })).toHaveFocus();
  await user.keyboard("{Home}");
  expect(screen.getByRole("menuitem", { name: "Copy ID" })).toHaveFocus();
  await user.keyboard("{End}");
  expect(screen.getByRole("menuitem", { name: "Rename" })).toHaveFocus();
});

test("typing letters jumps to the item that starts with them", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  await user.keyboard("q");
  expect(screen.getByRole("menuitem", { name: "Quarantine ledger" })).toHaveFocus();
});

test("what is typed in a row narrows the match: 're' reaches Rename", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  await user.keyboard("re");

  expect(screen.getByRole("menuitem", { name: "Rename" })).toHaveFocus();
});

test("Enter runs the item, closes the menu and returns the focus to the button first", async () => {
  const user = userEvent.setup();
  let focusedWhenRun: Element | null = null;
  render(<Actions onCopy={() => (focusedWhenRun = document.activeElement)} />);
  const button = screen.getByRole("button", { name: "More actions" });
  await user.click(button);

  await user.keyboard("{Enter}");

  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(button).toHaveFocus();
  expect(focusedWhenRun).toBe(button);
});

test("a disabled item does nothing", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  await user.click(screen.getByRole("menuitem", { name: "Archive" }));

  expect(screen.getByRole("menu")).toBeInTheDocument();
});

test("Esc closes the menu and returns the focus to the button; the Down arrow on the button opens it", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  const button = screen.getByRole("button", { name: "More actions" });
  await user.click(button);

  await user.keyboard("{Escape}");
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(button).toHaveFocus();

  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("menu")).toBeInTheDocument();
});

test("Tab leaves the menu: it closes and the focus goes on after the button", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  await user.tab();

  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
});

test("a destructive item is marked for its styling and still says what it does in words", async () => {
  const user = userEvent.setup();
  render(<Actions />);
  await user.click(screen.getByRole("button", { name: "More actions" }));

  expect(screen.getByRole("menuitem", { name: "Quarantine ledger" })).toHaveAttribute("data-destructive");
  expect(screen.getByRole("menuitem", { name: "Copy ID" })).not.toHaveAttribute("data-destructive");
});

test("on a phone the same menu opens as a bottom sheet", async () => {
  stubViewport(true);
  const user = userEvent.setup();
  const onCopy = vi.fn();
  render(<Actions onCopy={onCopy} />);
  const button = screen.getByRole("button", { name: "More actions" });

  await user.click(button);

  const sheet = screen.getByRole("dialog", { name: "More actions" });
  expect(sheet).toHaveAttribute("aria-modal", "true");
  expect(screen.getByRole("menu", { name: "More actions" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Copy ID" })).toHaveFocus();

  await user.click(screen.getByRole("menuitem", { name: "Copy ID" }));

  expect(onCopy).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(button).toHaveFocus();
});

test("a large menu has the 44 px button of a phone", () => {
  render(
    <Menu label="More actions" size="lg">
      <MenuItem label="Copy ID" onSelect={() => undefined} />
    </Menu>,
  );

  expect(screen.getByRole("button", { name: "More actions" })).toHaveAttribute("data-size", "lg");
});

test("a keepOpen item runs without closing the menu, and the item can close it when it is done", async () => {
  const user = userEvent.setup();
  // What an item that opens its own confirmation does once the confirmed action is finished.
  function Done() {
    const close = useMenuClose();
    return <MenuItem label="Finish" keepOpen onSelect={close} />;
  }
  const onSelect = vi.fn();
  render(
    <Menu label="More actions">
      <MenuItem label="Lift" keepOpen onSelect={onSelect} />
      <Done />
    </Menu>,
  );
  const button = screen.getByRole("button", { name: "More actions" });
  await user.click(button);

  await user.click(screen.getByRole("menuitem", { name: "Lift" }));

  expect(onSelect).toHaveBeenCalledOnce();
  expect(screen.getByRole("menu")).toBeInTheDocument();

  // An item may close the menu itself when its own work is done; the focus is then on the button.
  await user.click(screen.getByRole("menuitem", { name: "Finish" }));

  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(button).toHaveFocus();
});
