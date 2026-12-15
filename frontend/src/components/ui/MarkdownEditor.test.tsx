import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { MarkdownEditor, MarkdownHelp, type MarkdownMode } from "./MarkdownEditor";

/** A ResizeObserver that reports one fixed width as soon as it is asked to watch. */
function stubEditorWidth(width: number) {
  class FakeObserver {
    constructor(private readonly callback: ResizeObserverCallback) {}
    observe(target: Element) {
      this.callback([{ target, contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver);
    }
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", FakeObserver);
}

afterEach(() => {
  vi.unstubAllGlobals();
  // jsdom has no execCommand; a test that adds one removes it.
  Reflect.deleteProperty(document, "execCommand");
});

function Field({
  initial = "",
  maxLength,
  defaultMode,
  onChange,
}: {
  initial?: string;
  maxLength?: number;
  defaultMode?: MarkdownMode;
  onChange?: (value: string) => void;
}) {
  const [value, setValue] = useState(initial);
  return (
    <MarkdownEditor
      label="Brief"
      value={value}
      maxLength={maxLength}
      defaultMode={defaultMode}
      onChange={(next) => {
        setValue(next);
        onChange?.(next);
      }}
    />
  );
}

const box = () => screen.getByRole("textbox", { name: "Brief" }) as HTMLTextAreaElement;

/** Selects `from`..`to` of the field's text, as a drag would. */
function select(from: number, to: number) {
  box().focus();
  box().setSelectionRange(from, to);
}

test("the textarea is named by the label, with a toolbar that offers exactly what the panel renders", () => {
  render(<Field />);

  const toolbar = screen.getByRole("toolbar", { name: "Formatting" });
  expect(within(toolbar).getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual([
    "Heading",
    "Bold",
    "Inline code",
    "Bulleted list",
    "Numbered list",
    "Checklist",
    "Code block",
    "Table",
  ]);
  // The parser reads no italics and no links, so there is nothing to offer for them.
  expect(within(toolbar).queryByRole("button", { name: /italic|link/i })).not.toBeInTheDocument();
  expect(toolbar).toHaveAttribute("aria-controls", box().id);
});

test("Bold wraps the selection, keeps it selected inside the marks and a second press takes them off", async () => {
  const user = userEvent.setup();
  render(<Field initial="make it clear" />);
  select(8, 13);

  await user.click(screen.getByRole("button", { name: "Bold" }));

  expect(box()).toHaveValue("make it **clear**");
  expect([box().selectionStart, box().selectionEnd]).toEqual([10, 15]);
  expect(box()).toHaveFocus();

  await user.click(screen.getByRole("button", { name: "Bold" }));
  expect(box()).toHaveValue("make it clear");
});

test("Bold with nothing selected inserts a word to type over", async () => {
  const user = userEvent.setup();
  render(<Field initial="ab" />);
  select(1, 1);

  await user.click(screen.getByRole("button", { name: "Bold" }));

  expect(box()).toHaveValue("a**bold**b");
  expect(box().value.slice(box().selectionStart, box().selectionEnd)).toBe("bold");
});

test("a checklist button turns the selected lines into task-list items the preview shows as checkboxes", async () => {
  const user = userEvent.setup();
  render(<Field initial={"Both fields visible\nA migration"} defaultMode="split" />);
  select(0, 30);

  await user.click(screen.getByRole("button", { name: "Checklist" }));

  expect(box()).toHaveValue("- [ ] Both fields visible\n- [ ] A migration");
  const preview = screen.getByRole("region", { name: "Preview of Brief" });
  expect(within(preview).getAllByRole("checkbox")).toHaveLength(2);
  expect(within(preview).getByRole("checkbox", { name: "Both fields visible" })).not.toBeChecked();
});

test("Table and Code block insert their template on their own lines", async () => {
  const user = userEvent.setup();
  render(<Field initial="Prices" />);
  select(6, 6);

  await user.click(screen.getByRole("button", { name: "Table" }));

  expect(box()).toHaveValue("Prices\n| Column | Column |\n| --- | --- |\n| Cell | Cell |");
  expect(box().value.slice(box().selectionStart, box().selectionEnd)).toBe("Column");
});

test("the toolbar goes through execCommand when the browser has it, so undo keeps working, and does not apply the edit twice", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  // What a browser's insertText does: replace the selection and fire `input`.
  const execCommand = vi.fn((_command: string, _ui: boolean, text: string) => {
    box().setRangeText(text, box().selectionStart, box().selectionEnd, "end");
    box().dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  });
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  render(<Field initial="make it clear" onChange={onChange} />);
  select(8, 13);

  await user.click(screen.getByRole("button", { name: "Bold" }));

  expect(execCommand).toHaveBeenCalledWith("insertText", false, "**clear**");
  expect(box()).toHaveValue("make it **clear**");
  expect(onChange).toHaveBeenLastCalledWith("make it **clear**");
});

test("the toolbar never grows the text past maxLength, and the count says where it stands", async () => {
  const user = userEvent.setup();
  render(<Field initial="abcdefgh" maxLength={10} />);
  select(0, 8);

  await user.click(screen.getByRole("button", { name: "Bold" })); // would be 12 characters

  expect(box()).toHaveValue("abcdefgh");
  expect(screen.getByText(/8 \/ 10/)).toBeInTheDocument();
});

test("the count turns into words near and at the limit", async () => {
  const user = userEvent.setup();
  render(<Field initial="abcdefghi" maxLength={10} />);

  // The last tenth: announced politely.
  expect(screen.getByRole("status")).toHaveTextContent("1 character left");

  await user.type(box(), "j");
  expect(screen.getByText(/10 \/ 10/)).toHaveTextContent("limit reached");
  expect(screen.getByRole("status")).toHaveTextContent("Limit reached");
});

test("on a desktop Split is the default: source and preview are both there; Write hides the preview, Preview hides the toolbar", async () => {
  const user = userEvent.setup();
  render(<Field initial={"## Why\n\nBecause **it** broke"} />);

  expect(screen.getByRole("radio", { name: "Split" })).toBeChecked();
  expect(box()).toBeVisible();
  const preview = screen.getByRole("region", { name: "Preview of Brief" });
  expect(within(preview).getByRole("heading", { name: "Why" })).toBeInTheDocument();
  expect(within(preview).getByText("it").tagName).toBe("STRONG");

  await user.click(screen.getByRole("radio", { name: "Write" }));
  expect(screen.queryByRole("region", { name: "Preview of Brief" })).not.toBeInTheDocument();
  expect(screen.getByRole("toolbar")).toBeInTheDocument();

  await user.click(screen.getByRole("radio", { name: "Preview" }));
  expect(screen.getByRole("region", { name: "Preview of Brief" })).toBeInTheDocument();
  expect(screen.queryByRole("toolbar")).not.toBeInTheDocument();
  // The text stays in the document (hidden), so nothing is lost by looking at the preview.
  expect(screen.getByLabelText("Brief", { selector: "textarea", exact: true })).toHaveValue("## Why\n\nBecause **it** broke");
});

test("the preview shows only what the parser reads: a link is its words, raw HTML stays text", () => {
  render(<Field initial={"[docs](https://example.com) <b>x</b>"} defaultMode="preview" />);

  const preview = screen.getByRole("region", { name: "Preview of Brief" });
  expect(within(preview).queryByRole("link")).not.toBeInTheDocument();
  expect(preview).toHaveTextContent("docs <b>x</b>");
});

test("an empty preview says so", () => {
  render(<Field defaultMode="preview" />);

  expect(screen.getByText("Nothing to preview yet.")).toBeInTheDocument();
});

test("on a phone Write is the default and Split is not offered", () => {
  stubViewport(true);
  render(<Field initial="text" />);

  expect(screen.getByRole("radio", { name: "Write" })).toBeChecked();
  expect(screen.queryByRole("radio", { name: "Split" })).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Preview of Brief" })).not.toBeInTheDocument();
});

test("the toolbar is one Tab stop and the arrow keys move inside it", async () => {
  const user = userEvent.setup();
  render(<Field />);
  const toolbar = screen.getByRole("toolbar");

  screen.getByRole("button", { name: "Heading" }).focus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("button", { name: "Bold" })).toHaveFocus();
  await user.keyboard("{End}");
  expect(screen.getByRole("button", { name: "Table" })).toHaveFocus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("button", { name: "Heading" })).toHaveFocus();

  const stops = within(toolbar)
    .getAllByRole("button")
    .filter((button) => button.tabIndex === 0);
  expect(stops).toHaveLength(1);
});

test("the help card lists the syntax and says links and italics are plain text", () => {
  render(<MarkdownHelp />);

  const card = screen.getByRole("region", { name: "Markdown in Beacon" });
  expect(within(card).getByText("**bold**")).toBeInTheDocument();
  expect(within(card).getByText("- [ ] item")).toBeInTheDocument();
  expect(card).toHaveTextContent("Links and italics show as plain text");
});

test("where two columns do not fit the editor's own width, Split is not offered and Write is shown", () => {
  stubEditorWidth(420);
  render(<Field initial="text" />);

  expect(screen.queryByRole("radio", { name: "Split" })).not.toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Write" })).toBeChecked();
  expect(screen.queryByRole("region", { name: "Preview of Brief" })).not.toBeInTheDocument();
});

test("a wide editor keeps Split, whatever the window is", () => {
  stubEditorWidth(900);
  render(<Field initial="text" />);

  expect(screen.getByRole("radio", { name: "Split" })).toBeChecked();
});

test("an editor that was narrow and grows gets Split back", () => {
  let report: (width: number) => void = () => undefined;
  class Observer {
    constructor(private readonly callback: ResizeObserverCallback) {}
    observe(target: Element) {
      report = (width) => this.callback([{ target, contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver);
      report(420);
    }
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", Observer);
  render(<Field initial="text" />);
  expect(screen.queryByRole("radio", { name: "Split" })).not.toBeInTheDocument();

  act(() => report(900));

  expect(screen.getByRole("radio", { name: "Split" })).toBeChecked();
});

test("a toolbar button that would go over maxLength says why instead of doing nothing", async () => {
  const user = userEvent.setup();
  render(<Field initial="abcdefgh" maxLength={10} />);
  select(0, 8);

  await user.click(screen.getByRole("button", { name: "Bold" }));
  expect(screen.getByText("That would go over the limit.")).toBeInTheDocument();

  await user.type(box(), "x");
  expect(screen.queryByText("That would go over the limit.")).not.toBeInTheDocument();
});

test("a required field that is invalid while hidden in Preview switches to Write, where the user can fill it", async () => {
  const user = userEvent.setup();
  const { container } = render(<MarkdownEditor label="Brief" value="" onChange={() => undefined} required />);
  await user.click(screen.getByRole("radio", { name: "Preview" }));
  const hidden = container.querySelector("textarea");
  if (!hidden) throw new Error("no textarea");

  fireEvent.invalid(hidden);

  expect(screen.getByRole("radio", { name: "Write" })).toBeChecked();
  expect(box()).toBeVisible();
});

test("when execCommand claims success but the text is not what was asked for, the edit is applied anyway", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  Object.defineProperty(document, "execCommand", { value: vi.fn(() => true), configurable: true });
  render(<Field initial="make it clear" onChange={onChange} />);
  select(8, 13);

  await user.click(screen.getByRole("button", { name: "Bold" }));

  expect(box()).toHaveValue("make it **clear**");
  expect(onChange).toHaveBeenLastCalledWith("make it **clear**");
});
