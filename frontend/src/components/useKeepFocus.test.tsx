import { render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { describe, expect, it } from "vitest";
import { useKeepFocusWhenRemoved } from "./useKeepFocus";

function Removable({ shown }: { shown: boolean }) {
  return <main tabIndex={-1}>{shown && <Card />}</main>;
}

function Card() {
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <section data-focus-home tabIndex={-1} aria-label="card">
      <button ref={button}>Accept</button>
    </section>
  );
}

function Nested({ shown }: { shown: boolean }) {
  return (
    <main tabIndex={-1}>
      <section data-focus-home tabIndex={-1} aria-label="outer">
        {shown && <Card />}
      </section>
    </main>
  );
}

describe("useKeepFocusWhenRemoved", () => {
  it("moves the focus to the nearest home that is still there when the focused button goes", async () => {
    const { rerender } = render(<Nested shown />);
    screen.getByRole("button", { name: "Accept" }).focus();
    rerender(<Nested shown={false} />);
    await waitFor(() => expect(screen.getByLabelText("outer")).toHaveFocus());
  });

  it("falls back to the page's main area when no home is left", async () => {
    const { rerender, container } = render(<Removable shown />);
    screen.getByRole("button", { name: "Accept" }).focus();
    rerender(<Removable shown={false} />);
    await waitFor(() => expect(container.querySelector("main")).toHaveFocus());
  });

  it("leaves the focus alone when the button did not have it", async () => {
    const { rerender } = render(<Nested shown />);
    const outside = document.createElement("input");
    document.body.append(outside);
    outside.focus();
    rerender(<Nested shown={false} />);
    await Promise.resolve();
    expect(outside).toHaveFocus();
    outside.remove();
  });
});
