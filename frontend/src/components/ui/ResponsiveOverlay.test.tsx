import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { setViewport, stubViewport } from "../../test/viewport";
import { ResponsiveOverlay } from "./ResponsiveOverlay";

afterEach(() => vi.unstubAllGlobals());

function Move() {
  return (
    <ResponsiveOverlay trigger={(props) => <button {...props}>Move to…</button>} title="Move t-1042" hint="Esc closes">
      {({ close }) => <button onClick={close}>Move to Review</button>}
    </ResponsiveOverlay>
  );
}

test("on a desktop it is a popover: a non-modal dialog that leaves the page scrollable", async () => {
  stubViewport(false);
  const user = userEvent.setup();
  render(<Move />);

  await user.click(screen.getByRole("button", { name: "Move to…" }));

  expect(screen.getByRole("dialog", { name: "Move t-1042" })).not.toHaveAttribute("aria-modal");
  expect(document.body.style.overflow).toBe("");
});

test("on a phone the same children are a bottom sheet: modal, page locked, Close button", async () => {
  stubViewport(true);
  const user = userEvent.setup();
  render(<Move />);
  const trigger = screen.getByRole("button", { name: "Move to…" });

  await user.click(trigger);

  expect(screen.getByRole("dialog", { name: "Move t-1042" })).toHaveAttribute("aria-modal", "true");
  expect(document.body.style.overflow).toBe("hidden");
  expect(trigger).toHaveAttribute("aria-controls", screen.getByRole("dialog").id);

  await user.click(screen.getByRole("button", { name: "Move to Review" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

test("rotating a phone to a desktop width while it is open swaps the sheet for the popover", async () => {
  stubViewport(true);
  const user = userEvent.setup();
  render(<Move />);
  await user.click(screen.getByRole("button", { name: "Move to…" }));
  expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "true");

  act(() => setViewport(false));

  expect(screen.getByRole("dialog", { name: "Move t-1042" })).not.toHaveAttribute("aria-modal");
});

test("a footer given as a function gets close, so its button can end the overlay and return the focus", async () => {
  stubViewport(false);
  const user = userEvent.setup();
  render(
    <ResponsiveOverlay
      trigger={(props) => <button {...props}>Preview</button>}
      title="ADR page preview"
      footer={({ close }) => <button onClick={close}>Close preview</button>}
    >
      {() => <p>The page</p>}
    </ResponsiveOverlay>,
  );
  const trigger = screen.getByRole("button", { name: "Preview" });
  await user.click(trigger);

  await user.click(screen.getByRole("button", { name: "Close preview" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});
