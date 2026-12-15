import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { createBrowserRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { vi } from "vitest";
import { FullscreenModal } from "../FullscreenModal";
import { BottomSheet } from "../BottomSheet";
import { useBackDismiss } from "./useBackDismiss";

// jsdom runs history traversals asynchronously, as a browser does: wait for the popstate.
const back = async () => {
  window.history.back();
  await new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
};

beforeEach(() => window.history.replaceState(null, "", "/start"));
// Unmounting removes the overlay's history entry with a traversal that finishes later: let it finish
// before the next test, or its popstate lands in that test.
afterEach(async () => {
  cleanup();
  await new Promise((resolve) => setTimeout(resolve, 30));
});

function Layer({ name, log, active = true }: { name: string; log: string[]; active?: boolean }) {
  useBackDismiss(() => log.push(name), active);
  return null;
}

test("Back reaches the overlay's handler and leaves the page where it was", async () => {
  const log: string[] = [];
  render(<Layer name="sheet" log={log} />);

  await back();

  expect(log).toEqual(["sheet"]);
  expect(window.location.pathname).toBe("/start");
});

test("only the innermost of nested overlays hears Back", async () => {
  const log: string[] = [];
  render(
    <>
      <Layer name="modal" log={log} />
      <Layer name="sheet" log={log} />
    </>,
  );

  await back();

  expect(log).toEqual(["sheet"]);
});

test("a normal close takes its history entry away again, so Back then leaves the page as if the overlay never was", async () => {
  const log: string[] = [];
  window.history.pushState(null, "", "/next");
  const { rerender } = render(<Layer name="sheet" log={log} active />);
  const lengthOpen = window.history.length;
  expect(lengthOpen).toBeGreaterThan(0);

  rerender(<Layer name="sheet" log={log} active={false} />);
  await new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
  expect(log).toEqual([]); // closing is not a Back

  await back();
  expect(window.location.pathname).toBe("/start");
  expect(log).toEqual([]);
});

function Page({ confirmDiscard }: { confirmDiscard?: () => boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>New task</button>
      <FullscreenModal
        open={open}
        title="New task"
        onCancel={() => setOpen(false)}
        dirty
        confirmDiscard={confirmDiscard}
        primary={{ label: "Create", onClick: () => undefined }}
      >
        <input aria-label="Title" />
      </FullscreenModal>
    </>
  );
}

function mountRouter(confirmDiscard?: () => boolean) {
  const router = createBrowserRouter([{ path: "*", element: <Page confirmDiscard={confirmDiscard} /> }]);
  render(<RouterProvider router={router} />);
  return router;
}

test("with the app's browser router, Back on a clean modal closes it and the route does not change", async () => {
  const user = userEvent.setup();
  const router = mountRouter();
  await user.click(screen.getByRole("button", { name: "New task" }));

  await back();

  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(router.state.location.pathname).toBe("/start");
  expect(window.location.pathname).toBe("/start");
});

test("Back on a dirty modal asks first; the answer no keeps it open and the next Back asks again", async () => {
  const user = userEvent.setup();
  const confirmDiscard = vi.fn(() => false);
  const router = mountRouter(confirmDiscard);
  await user.click(screen.getByRole("button", { name: "New task" }));

  await back();
  await waitFor(() => expect(confirmDiscard).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/start");

  await back();
  await waitFor(() => expect(confirmDiscard).toHaveBeenCalledTimes(2));
  expect(screen.getByRole("dialog")).toBeInTheDocument();

  confirmDiscard.mockReturnValue(true);
  await back();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

test("Back dismisses a bottom sheet", async () => {
  const user = userEvent.setup();
  function Host() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>Reply</button>
        <BottomSheet open={open} onClose={() => setOpen(false)} title="Reply">
          <p>Body</p>
        </BottomSheet>
      </>
    );
  }
  render(<Host />);
  await user.click(screen.getByRole("button", { name: "Reply" }));

  await back();

  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Reply" })).toHaveFocus();
});
