import { render, screen } from "@testing-library/react";
import type { SessionStatus } from "../api/client";
import { StatusPill } from "./StatusPill";

const STATUSES: SessionStatus[] = ["working", "idle", "waiting", "error", "done"];

test.each(STATUSES)("the %s pill names its status in words, with a decorative lamp", (status) => {
  render(<StatusPill status={status} />);
  const pill = screen.getByText(status);
  expect(pill).toHaveAttribute("data-tone", status);
  // The lamp is the colour only; a screen reader reads the word.
  expect(pill.firstElementChild).toHaveAttribute("aria-hidden", "true");
});
