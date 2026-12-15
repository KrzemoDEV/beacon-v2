import { editFor, type MarkdownAction } from "./markdownEdit";

/** What the text becomes, with the new selection marked `[` `]`: the whole effect of a toolbar button. */
function apply(action: MarkdownAction, text: string, start: number, end = start): string {
  const edit = editFor(action, text, start, end);
  const next = text.slice(0, edit.from) + edit.insert + text.slice(edit.to);
  return `${next.slice(0, edit.selectStart)}[${next.slice(edit.selectStart, edit.selectEnd)}]${next.slice(edit.selectEnd)}`;
}

test.each([
  { name: "wraps a word", text: "make it clear", start: 8, end: 13, expected: "make it **[clear]**" },
  { name: "leaves the space at a selection's edge outside", text: "say hello now", start: 3, end: 10, expected: "say **[hello]** now" },
  { name: "unwraps what is wrapped around the selection", text: "a **word** b", start: 4, end: 8, expected: "a [word] b" },
  { name: "unwraps a selection that includes its marks", text: "a **word** b", start: 2, end: 10, expected: "a [word] b" },
  { name: "puts a placeholder to type over at a bare caret", text: "ab", start: 1, end: 1, expected: "a**[bold]**b" },
  { name: "wraps each line on its own, for bold is read per line", text: "one\n\ntwo", start: 0, end: 8, expected: "[**one**\n\n**two**]" },
])("bold $name", ({ text, start, end, expected }) => {
  expect(apply("bold", text, start, end)).toBe(expected);
});

test("inline code wraps a word and toggles off again", () => {
  expect(apply("code", "run make test", 4, 13)).toBe("run `[make test]`");
  expect(apply("code", "run `make test`", 5, 14)).toBe("run [make test]");
});

test("inline code over several lines becomes a code block, since a line break cannot be in code", () => {
  expect(apply("code", "a\nb", 0, 3)).toBe("```\n[a\nb]\n```");
});

test("a code block starts on its own line and holds the selection; an empty one leaves the caret inside", () => {
  expect(apply("codeBlock", "see: npm test", 5, 13)).toBe("see: \n```\n[npm test]\n```");
  expect(apply("codeBlock", "", 0)).toBe("```\n[]\n```");
});

test.each([
  { action: "bullets", text: "one\ntwo", expected: "[- one\n- two]" },
  { action: "numbers", text: "one\ntwo", expected: "[1. one\n2. two]" },
  { action: "checklist", text: "one\ntwo", expected: "[- [ ] one\n- [ ] two]" },
] as const)("$action prefixes every line the selection touches", ({ action, text, expected }) => {
  expect(apply(action, text, 0, text.length)).toBe(expected);
});

test("a list button on a bare caret acts on that line and keeps the caret in it", () => {
  expect(apply("bullets", "alpha\nbeta", 8)).toBe("alpha\n- be[]ta");
});

test("the same list button again takes the markers off; another one replaces them", () => {
  expect(apply("bullets", "- one\n- two", 0, 11)).toBe("[one\ntwo]");
  expect(apply("checklist", "- one\n- two", 0, 11)).toBe("[- [ ] one\n- [ ] two]");
  expect(apply("numbers", "- [ ] one\n- [x] two", 0, 19)).toBe("[1. one\n2. two]");
  expect(apply("checklist", "- [ ] one\n- [x] two", 0, 19)).toBe("[one\ntwo]");
});

test("blank lines in a selected list are skipped and not numbered", () => {
  expect(apply("numbers", "one\n\ntwo", 0, 8)).toBe("[1. one\n\n2. two]");
});

test("a list keeps the indent of a nested line", () => {
  expect(apply("bullets", "  nested", 0, 8)).toBe("[  - nested]");
});

test("a selection that ends right after a line break does not take the next line", () => {
  expect(apply("bullets", "one\ntwo", 0, 4)).toBe("[- one]\ntwo");
});

test("heading cycles none -> ## -> ### -> none, and lifts a # to ##", () => {
  expect(apply("heading", "Why", 0)).toBe("## []Why");
  expect(apply("heading", "## Why", 3)).toBe("### []Why");
  expect(apply("heading", "### Why", 4)).toBe("[]Why");
  expect(apply("heading", "# Why", 2)).toBe("## []Why");
});

test("a table is added after the selection, on its own lines, with the first column title selected", () => {
  expect(apply("table", "", 0)).toBe("| [Column] | Column |\n| --- | --- |\n| Cell | Cell |");
  expect(apply("table", "Prices", 6)).toBe("Prices\n| [Column] | Column |\n| --- | --- |\n| Cell | Cell |");
});

test("a caret at the very start of a text that begins with a blank line edits that blank line, not the one after it", () => {
  const edit = editFor("bullets", "\nfoo", 0, 0);

  expect(edit.from).toBeLessThanOrEqual(edit.to);
  expect(apply("bullets", "\nfoo", 0)).toBe("- []\nfoo");
  expect(apply("heading", "\nfoo", 0)).toBe("## []\nfoo");
});
