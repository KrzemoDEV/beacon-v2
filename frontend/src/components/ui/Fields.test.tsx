import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { NumberStepper } from "./NumberStepper";
import { TextArea } from "./TextArea";
import { TextField } from "./TextField";
import { TitleInput } from "./TitleInput";

afterEach(() => vi.unstubAllGlobals());

function Branch({ error }: { error?: string }) {
  const [value, setValue] = useState("main");
  return <TextField label="Base branch" value={value} onChange={setValue} hint="The task's branch starts from here." error={error} />;
}

test("a text field is named by its label, edits through onChange and points at its hint", async () => {
  const user = userEvent.setup();
  render(<Branch />);
  const input = screen.getByRole("textbox", { name: "Base branch" });

  await user.clear(input);
  await user.type(input, "develop");

  expect(input).toHaveValue("develop");
  expect(input).toHaveAccessibleDescription("The task's branch starts from here.");
  expect(input).not.toHaveAttribute("aria-invalid");
});

test("an error replaces the hint, is announced and marks the field invalid", () => {
  render(<Branch error="No such branch" />);

  const input = screen.getByRole("textbox", { name: "Base branch" });
  expect(input).toBeInvalid();
  expect(input).toHaveAccessibleDescription("No such branch");
  expect(screen.getByRole("alert")).toHaveTextContent("No such branch");
});

test("other input attributes reach the input", () => {
  render(<TextField label="Slug" value="" onChange={() => undefined} maxLength={40} required />);

  const input = screen.getByRole("textbox", { name: "Slug" });
  expect(input).toHaveAttribute("maxlength", "40");
  expect(input).toBeRequired();
});

test("a title input is a labelled single line field with a hint, and edits like any other", async () => {
  const user = userEvent.setup();
  function Title() {
    const [value, setValue] = useState("");
    return <TitleInput label="Title" value={value} onChange={setValue} hint="One line, shown on the board." />;
  }
  render(<Title />);
  const input = screen.getByRole("textbox", { name: "Title" });

  await user.type(input, "Add retry headers");

  expect(input).toHaveValue("Add retry headers");
  expect(input).toHaveAccessibleDescription("One line, shown on the board.");
  expect(input.tagName).toBe("INPUT");
});

test("the title input is smaller on a phone", () => {
  stubViewport(true);
  const { container } = render(<TitleInput label="Title" value="" onChange={() => undefined} />);

  expect(container.firstElementChild).toHaveAttribute("data-size", "phone");
});

function Attempts({ onChange = () => undefined }: { onChange?: (value: number) => void }) {
  const [value, setValue] = useState(3);
  return (
    <NumberStepper
      label="Max attempts"
      value={value}
      min={1}
      max={5}
      suffix="attempts before it fails"
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

test("the stepper is a spinbutton with its range, a numeric keyboard and quiet live region", () => {
  render(<Attempts />);

  const input = screen.getByRole("spinbutton", { name: "Max attempts" });
  expect(input).toHaveValue("3");
  expect(input).toHaveAttribute("aria-valuemin", "1");
  expect(input).toHaveAttribute("aria-valuemax", "5");
  expect(input).toHaveAttribute("aria-valuenow", "3");
  expect(input).toHaveAttribute("inputmode", "numeric");
  expect(screen.getByRole("group", { name: "Max attempts" })).toHaveAttribute("aria-live", "off");
  expect(screen.getByText("attempts before it fails")).toBeInTheDocument();
});

test("the buttons step by one and stop at the limits without losing the focus", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Attempts onChange={onChange} />);
  const input = screen.getByRole("spinbutton");

  await user.click(screen.getByRole("button", { name: "Increase Max attempts" }));
  await user.click(screen.getByRole("button", { name: "Increase Max attempts" }));
  expect(input).toHaveValue("5");
  const plus = screen.getByRole("button", { name: "Increase Max attempts" });
  expect(plus).toHaveAttribute("aria-disabled", "true");

  await user.click(plus);
  expect(input).toHaveValue("5");
  expect(onChange.mock.calls).toEqual([[4], [5]]);
  expect(plus).toHaveFocus();

  await user.click(screen.getByRole("button", { name: "Decrease Max attempts" }));
  expect(input).toHaveValue("4");
});

test("the Up and Down arrows step the value", async () => {
  const user = userEvent.setup();
  render(<Attempts />);
  await user.click(screen.getByRole("spinbutton"));

  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("spinbutton")).toHaveValue("4");
  await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}");
  expect(screen.getByRole("spinbutton")).toHaveValue("1");
});

test("typing replaces the number; letters are ignored; an out of range or empty text settles on leaving", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<Attempts onChange={onChange} />);
  const input = screen.getByRole("spinbutton");

  await user.clear(input);
  expect(input).toHaveValue("");
  await user.type(input, "a4");
  expect(input).toHaveValue("4");
  expect(onChange).toHaveBeenLastCalledWith(4);

  await user.clear(input);
  await user.type(input, "9");
  expect(input).toHaveValue("9");
  expect(onChange).toHaveBeenLastCalledWith(4); // 9 is out of range: not reported while typing
  await user.tab();
  expect(input).toHaveValue("5");
  expect(onChange).toHaveBeenLastCalledWith(5);

  await user.clear(input);
  await user.tab();
  expect(input).toHaveValue("5");
});

test("a hidden label still names the field", () => {
  render(<TextField label="Reason for the proposal" hideLabel value="" onChange={() => undefined} />);

  const input = screen.getByRole("textbox", { name: "Reason for the proposal" });
  expect(input).toBeInTheDocument();
  expect(screen.getByText("Reason for the proposal")).toHaveClass("visually-hidden");
});

function Brief({ error }: { error?: string }) {
  const [value, setValue] = useState("");
  return <TextArea label="Review body" value={value} onChange={setValue} rows={4} hint="Optional with drafts." error={error} />;
}

test("a text area is named by its label, edits through onChange and points at its hint", async () => {
  const user = userEvent.setup();
  render(<Brief />);
  const area = screen.getByRole("textbox", { name: "Review body" });

  await user.type(area, "Looks good{Enter}Ship it");

  expect(area.tagName).toBe("TEXTAREA");
  expect(area).toHaveValue("Looks good\nShip it");
  expect(area).toHaveAttribute("rows", "4");
  expect(area).toHaveAccessibleDescription("Optional with drafts.");
});

test("a text area's error replaces the hint, is announced and marks it invalid", () => {
  render(<Brief error="Too long" />);

  expect(screen.getByRole("textbox", { name: "Review body" })).toBeInvalid();
  expect(screen.getByRole("alert")).toHaveTextContent("Too long");
});

test("a text area can hide its label too", () => {
  render(<TextArea label="Result note" hideLabel value="" onChange={() => undefined} />);

  expect(screen.getByRole("textbox", { name: "Result note" })).toBeInTheDocument();
  expect(screen.getByText("Result note")).toHaveClass("visually-hidden");
});
