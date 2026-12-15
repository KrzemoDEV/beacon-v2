import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { CopyField } from "./CopyField";

afterEach(() => vi.unstubAllGlobals());

test("the copy button is named after the field and copies the exact value", async () => {
  const user = userEvent.setup();
  render(<CopyField label="Panel password hash" value="BEACON_PANEL_PASSWORD_HASH=abc$def" hint="Run beacon-hash-password" />);

  await user.click(screen.getByRole("button", { name: "Copy Panel password hash" }));

  expect(await navigator.clipboard.readText()).toBe("BEACON_PANEL_PASSWORD_HASH=abc$def");
});

test("the field is a group named by its label and shows the value and the hint", () => {
  render(<CopyField label="Command" value="make test" hint="From the repository root" hintStyle="code" />);

  const group = screen.getByRole("group", { name: "Command" });
  expect(group).toHaveTextContent("make test");
  expect(group).toHaveTextContent("From the repository root");
});

test("Copied is announced politely, in a status that is always in the page", async () => {
  userEvent.setup(); // for its clipboard stand-in
  render(<CopyField label="Command" value="make test" />);
  const status = screen.getByRole("status");
  expect(status).toHaveTextContent("");

  fireEvent.click(screen.getByRole("button", { name: "Copy Command" }));
  await act(async () => {});

  expect(status).toHaveTextContent("Copied");
});

test("a prominent field has a full button with its own words, named exactly so", async () => {
  const user = userEvent.setup();
  render(<CopyField label="Install command · one-time" value="curl | sh" copyLabel="Copy command" prominent />);

  const button = screen.getByRole("button", { name: "Copy command" });
  expect(button).toHaveAttribute("data-variant", "primary");
  expect(button).toHaveAttribute("data-size", "md");

  await user.click(button);

  expect(await navigator.clipboard.readText()).toBe("curl | sh");
});

test("a prominent copy button is the 44 px target on a phone", () => {
  stubViewport(true);
  render(<CopyField label="Install command" value="curl | sh" copyLabel="Copy command" prominent />);

  expect(screen.getByRole("button", { name: "Copy command" })).toHaveAttribute("data-size", "lg");
});
