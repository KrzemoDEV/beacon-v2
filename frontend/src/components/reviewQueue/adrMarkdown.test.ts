import { expect, test } from "vitest";
import { fromMarkdown, toMarkdown, type AdrText } from "./adrMarkdown";

const CONTENT: AdrText = {
  title: "Apex paths redirect temporarily",
  context: "The apex lost its paths.\n\nA **second** paragraph with `/pl/*`.",
  options: [
    { name: "Temporary 302", pros: ["can reclaim"], cons: ["must stay"], chosen: true },
    { name: "Permanent 301", pros: [], cons: ["gives paths away"], chosen: false },
  ],
  decision: "302 for /projects/, /notes/ and /pl/*.",
  consequences: { positive: ["old links work"], negative: ["a redirect to keep"] },
  open_questions: ["Is a Polish version planned?"],
};

test("a draft survives the trip to Markdown and back", () => {
  expect(fromMarkdown(toMarkdown(CONTENT))).toEqual({ ok: true, content: CONTENT });
});

test("chosen is the text after the option's name, in any case", () => {
  const parsed = fromMarkdown("# T\n## Options\n### Keep it (Chosen)\n- pro: simple\n### Drop it\n- CON: loss");
  expect(parsed.ok && parsed.content.options).toEqual([
    { name: "Keep it", pros: ["simple"], cons: [], chosen: true },
    { name: "Drop it", pros: [], cons: ["loss"], chosen: false },
  ]);
});

test("missing sections are empty, an empty item is dropped", () => {
  const parsed = fromMarkdown("# Only a title\n\n## Open questions\n\n- \n- one");
  expect(parsed).toEqual({
    ok: true,
    content: {
      title: "Only a title",
      context: "",
      options: [],
      decision: "",
      consequences: { positive: [], negative: [] },
      open_questions: ["one"],
    },
  });
});

test("what does not fit the layout is named by line", () => {
  const parsed = fromMarkdown(
    [
      "No title here",
      "## Context",
      "fine",
      "## Rationale",
      "ignored",
      "## Options",
      "- Pro: before any option",
      "### A",
      "plain text",
      "- maybe",
      "## Consequences",
      "- Neutral: x",
      "## Context",
    ].join("\n"),
  );
  expect(parsed).toEqual({
    ok: false,
    problems: [
      'The draft needs a title: a first line "# Title".',
      'Line 1: text before the first "## " section.',
      'Line 4: "## Rationale" is not a section; the sections are Context, Options, Decision, Consequences, Open questions.',
      'Line 7: a pro or con before the first "### Option".',
      'Line 9: under Options, only "### Option" headings and "- Pro:" / "- Con:" items.',
      'Line 10: start the item with "Pro:" or "Con:".',
      'Line 12: start the item with "Positive:" or "Negative:".',
      'Line 13: "## Context" appears twice.',
    ],
  });
});

test("a line break inside a list item is folded into one line", () => {
  const text = toMarkdown({ ...CONTENT, open_questions: ["first\nsecond"] });
  expect(text).toContain("- first second\n");
});
