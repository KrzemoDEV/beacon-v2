import { render, screen } from "@testing-library/react";
import { Lamp } from "./Lamp";
import { StatusPill } from "./StatusPill";

test("a pill says its status in words: the label, else the tone's name", () => {
  render(
    <>
      <StatusPill tone="waiting" />
      <StatusPill tone="working" label="Active" />
    </>,
  );
  expect(screen.getByText("waiting")).toBeInTheDocument();
  expect(screen.getByText("Active")).toBeInTheDocument();
});

test("the lamp is decoration: hidden from a screen reader, so the word is read once", () => {
  render(<StatusPill tone="done" label="merged" />);
  const pill = screen.getByText("merged");
  expect(pill.querySelector("[aria-hidden='true']")).not.toBeNull();
  expect(pill).toHaveTextContent(/^merged$/);
});

test("a stale pill has a hollow lamp, a live one a solid lamp", () => {
  const { container } = render(
    <>
      <StatusPill tone="stale" label="offline" />
      <StatusPill tone="idle" />
    </>,
  );
  const [stale, idle] = Array.from(container.querySelectorAll(".ui-lamp"));
  expect(stale).toHaveAttribute("data-hollow", "true");
  expect(idle).not.toHaveAttribute("data-hollow");
});

test("a lamp alone is never announced", () => {
  const { container } = render(<Lamp tone="error" shape="bar" />);
  expect(container.firstElementChild).toHaveAttribute("aria-hidden", "true");
});
