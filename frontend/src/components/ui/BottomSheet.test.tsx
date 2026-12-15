import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { BottomSheet } from "./BottomSheet";

function Host({ footer, labelledBy }: { footer?: boolean; labelledBy?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Reply</button>
      <BottomSheet
        open={open}
        onClose={() => setOpen(false)}
        title="Reply to studio"
        labelledBy={labelledBy}
        footer={footer ? <button>Send</button> : undefined}
      >
        <label>
          Message
          <textarea />
        </label>
      </BottomSheet>
    </>
  );
}

test("a closed sheet renders nothing; an open one is a modal dialog named by its title", async () => {
  const user = userEvent.setup();
  render(<Host />);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Reply" }));

  const dialog = screen.getByRole("dialog", { name: "Reply to studio" });
  expect(dialog).toHaveAttribute("aria-modal", "true");
  expect(screen.getByRole("heading", { name: "Reply to studio" })).toBeInTheDocument();
});

test("focus goes to the first field of the body, not to Close", async () => {
  const user = userEvent.setup();
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Reply" }));

  expect(screen.getByRole("textbox", { name: "Message" })).toHaveFocus();
});

test.each([
  ["Esc", async (user: ReturnType<typeof userEvent.setup>) => user.keyboard("{Escape}")],
  ["Close", async (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Close" }))],
  [
    "the scrim",
    async (user: ReturnType<typeof userEvent.setup>) => {
      const scrim = document.querySelector(".ui-sheet-scrim");
      if (!scrim) throw new Error("no scrim");
      await user.click(scrim);
    },
  ],
])("%s closes the sheet and returns the focus to the button that opened it", async (_name, dismiss) => {
  const user = userEvent.setup();
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Reply" }));

  await dismiss(user);

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reply" })).toHaveFocus();
});

test("the page behind does not scroll while the sheet is open", async () => {
  const user = userEvent.setup();
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Reply" }));
  expect(document.body.style.overflow).toBe("hidden");

  await user.keyboard("{Escape}");
  expect(document.body.style.overflow).toBe("");
});

test("Tab stays inside the sheet, footer included", async () => {
  const user = userEvent.setup();
  render(<Host footer />);
  await user.click(screen.getByRole("button", { name: "Reply" }));

  await user.tab(); // Send
  expect(screen.getByRole("button", { name: "Send" })).toHaveFocus();
  await user.tab(); // wraps to the first control of the sheet
  expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
});

test("an element named by labelledBy names the dialog instead of the title", async () => {
  const user = userEvent.setup();
  render(
    <>
      <span id="better">Reply as owner</span>
      <Host labelledBy="better" />
    </>,
  );
  await user.click(screen.getByRole("button", { name: "Reply" }));

  expect(screen.getByRole("dialog", { name: "Reply as owner" })).toBeInTheDocument();
});
