import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef, useState, type ReactNode } from "react";
import { Portal } from "./Portal";
import { lockPage } from "./pageLock";
import { useEscapeKey } from "./useEscapeKey";
import { tabbables, useFocusTrap } from "./useFocusTrap";
import { useOutsideDismiss } from "./useOutsideDismiss";

// The shared behaviour of every overlay lives here, so it is tested here once; the components
// built on it test only what they add.

function Trapped({ trap = true, restore = true }: { trap?: boolean; restore?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Open</button>
      {open && <Box trap={trap} restore={restore} close={() => setOpen(false)} />}
      <button>Outside</button>
    </>
  );
}

function Box({ trap, restore, close }: { trap: boolean; restore: boolean; close: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useFocusTrap(ref, true, { modal: trap, restore });
  return (
    <div ref={ref} tabIndex={-1} role="dialog" aria-label="Box">
      <button>First</button>
      <input aria-label="Field" />
      <button onClick={close}>Last</button>
    </div>
  );
}

test("focus moves into the overlay, Tab and Shift+Tab cycle inside it, and Close returns focus to the opener", async () => {
  const user = userEvent.setup();
  render(<Trapped />);
  await user.click(screen.getByRole("button", { name: "Open" }));

  expect(screen.getByRole("button", { name: "First" })).toHaveFocus();

  await user.tab();
  await user.tab();
  expect(screen.getByRole("button", { name: "Last" })).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("button", { name: "First" })).toHaveFocus();
  await user.tab({ shift: true });
  expect(screen.getByRole("button", { name: "Last" })).toHaveFocus();

  await user.keyboard("{Enter}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open" })).toHaveFocus();
});

test("without a trap Tab leaves the overlay, and without restore the focus is not taken back", async () => {
  const user = userEvent.setup();
  render(<Trapped trap={false} restore={false} />);
  await user.click(screen.getByRole("button", { name: "Open" }));
  await user.tab();
  await user.tab();
  await user.tab();
  expect(screen.getByRole("button", { name: "Outside" })).toHaveFocus();

  await user.click(screen.getByRole("button", { name: "Open" }));
  await user.click(screen.getByRole("button", { name: "Last" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open" })).not.toHaveFocus();
});

test("tabbables skips disabled, hidden and tabindex -1 elements", () => {
  const { container } = render(
    <div>
      <button>One</button>
      <button disabled>Two</button>
      <button tabIndex={-1}>Three</button>
      <div hidden>
        <button>Four</button>
      </div>
      <a href="/x">Five</a>
    </div>,
  );

  expect(tabbables(container).map((element) => element.textContent)).toEqual(["One", "Five"]);
});

function Escapes({ log }: { log: string[] }) {
  const [inner, setInner] = useState(false);
  useEscapeKey(() => log.push("outer"));
  return (
    <>
      <button onClick={() => setInner(true)}>Open inner</button>
      {inner && <Inner done={() => setInner(false)} log={log} />}
    </>
  );
}
function Inner({ done, log }: { done: () => void; log: string[] }) {
  useEscapeKey(() => {
    log.push("inner");
    done();
  });
  return null;
}

test("Esc reaches only the innermost overlay, then the next one", async () => {
  const user = userEvent.setup();
  const log: string[] = [];
  render(<Escapes log={log} />);
  // The inner overlay opens after the outer one, as a popover does over a modal.
  await user.click(screen.getByRole("button", { name: "Open inner" }));

  await user.keyboard("{Escape}");
  await user.keyboard("{Escape}");

  expect(log).toEqual(["inner", "outer"]);
});

function Outside({ onOutside }: { onOutside: () => void }) {
  const panel = useRef<HTMLDivElement>(null);
  useOutsideDismiss((node) => !!panel.current?.contains(node), onOutside);
  return (
    <>
      <div ref={panel}>
        <button>Inside</button>
      </div>
      <button>Elsewhere</button>
    </>
  );
}

test("a press outside dismisses, a press inside does not", async () => {
  const user = userEvent.setup();
  const onOutside = vi.fn();
  render(<Outside onOutside={onOutside} />);

  await user.click(screen.getByRole("button", { name: "Inside" }));
  expect(onOutside).not.toHaveBeenCalled();

  await user.click(screen.getByRole("button", { name: "Elsewhere" }));
  expect(onOutside).toHaveBeenCalledTimes(1);
});

test("the page is locked by the first overlay and released by the last", () => {
  const a = document.createElement("div");
  const b = document.createElement("div");
  const releaseA = lockPage(a);
  const releaseB = lockPage(b);
  expect(document.body.style.overflow).toBe("hidden");

  releaseA();
  expect(document.body.style.overflow).toBe("hidden");
  releaseA(); // a second release of the same lock changes nothing
  expect(document.body.style.overflow).toBe("hidden");

  releaseB();
  expect(document.body.style.overflow).toBe("");
});

test("every overlay is drawn into one shared root under the body", () => {
  render(
    <>
      <Portal>
        <p>One</p>
      </Portal>
      <Portal>
        <p>Two</p>
      </Portal>
    </>,
  );

  const roots = document.querySelectorAll("#overlay-root");
  expect(roots).toHaveLength(1);
  expect(roots[0].parentElement).toBe(document.body);
  expect(roots[0]).toContainElement(screen.getByText("One"));
  expect(roots[0]).toContainElement(screen.getByText("Two"));
});

function Same({ log }: { log: string[] }) {
  useEscapeKey(() => log.push("parent"));
  return <SameChild log={log} />;
}
function SameChild({ log }: { log: string[] }) {
  useEscapeKey(() => log.push("child"));
  return null;
}

test("an overlay inside another one that mounts in the same render still gets Esc first", async () => {
  const user = userEvent.setup();
  const log: string[] = [];
  render(<Same log={log} />);

  await user.keyboard("{Escape}");

  expect(log).toEqual(["child"]);
});

function Modal({ children }: { children?: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useFocusTrap(ref);
  return (
    <div ref={ref} tabIndex={-1} role="dialog" aria-label="Modal">
      <button>One</button>
      <button>Two</button>
      {children}
    </div>
  );
}

test("Tab with the focus on <body> (the focused control was removed) goes into the modal, not the page behind", async () => {
  const user = userEvent.setup();
  render(
    <>
      <button>Page</button>
      <Portal>
        <Modal />
      </Portal>
    </>,
  );
  (document.activeElement as HTMLElement).blur();
  expect(document.body).toHaveFocus();

  await user.tab();
  expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
  (document.activeElement as HTMLElement).blur();
  await user.tab({ shift: true });
  expect(screen.getByRole("button", { name: "Two" })).toHaveFocus();
});

test("while a modal is open the page behind is inert; a sheet over a modal makes the modal inert too, and each release restores the layer below", () => {
  const { container } = render(<button>Page</button>);
  const first = document.createElement("div");
  const second = document.createElement("div");
  const root = document.createElement("div");
  root.id = "overlay-root";
  document.body.appendChild(root);
  root.append(first, second);

  const releaseFirst = lockPage(first);
  expect(container).toHaveAttribute("inert");
  expect(first).not.toHaveAttribute("inert");

  const releaseSecond = lockPage(second);
  expect(first).toHaveAttribute("inert");
  expect(second).not.toHaveAttribute("inert");
  expect(container).toHaveAttribute("inert");

  releaseSecond();
  expect(first).not.toHaveAttribute("inert");
  expect(container).toHaveAttribute("inert");
  expect(document.body.style.overflow).toBe("hidden");

  releaseFirst();
  expect(container).not.toHaveAttribute("inert");
  expect(document.body.style.overflow).toBe("");
  root.remove();
});

test("an element that was inert before stays inert after the lock is released", () => {
  const { container } = render(<button>Page</button>);
  container.setAttribute("inert", "");
  const modal = document.createElement("div");
  document.body.appendChild(modal);

  lockPage(modal)();

  expect(container).toHaveAttribute("inert");
  modal.remove();
});

function OpenerGone() {
  const [open, setOpen] = useState(false);
  return (
    <main>
      {!open && <button onClick={() => setOpen(true)}>Delete row</button>}
      {open && <Box trap restore close={() => setOpen(false)} />}
    </main>
  );
}

test("when the opener is gone by the time the overlay closes the focus goes to the page's main landmark, not <body>", async () => {
  const user = userEvent.setup();
  render(<OpenerGone />);
  await user.click(screen.getByRole("button", { name: "Delete row" }));

  await user.click(screen.getByRole("button", { name: "Last" }));

  expect(screen.getByRole("main")).toHaveFocus();
});
