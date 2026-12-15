/// <reference types="vite/client" />

// Under 16 px iOS Safari zooms the page in when a text field gets focus. mobile.css asks for 1rem on
// bare fields with `:where()`, which every `ui-` class outranks, so each text input of the library
// must reach 16 px on a phone by its own rules. This reads ui.css the way a phone applies it.
import { MOBILE_QUERY } from "./useIsMobile";

const UI = import.meta.glob<string>("./styles/ui.css", { query: "?raw", import: "default", eager: true })["./styles/ui.css"];
const ROOT = import.meta.glob<string>("./styles.css", { query: "?raw", import: "default", eager: true })["./styles.css"];

/** The text inputs of the library: the class each one's `<input>` or `<textarea>` carries. */
const INPUTS = ["ui-field-input", "ui-title-input-field", "ui-search-input", "ui-md-source", "ui-stepper-input"];

const tokens = new Map<string, number>(
  [...ROOT.matchAll(/(--text-[\w-]+)\s*:\s*(\d+(?:\.\d+)?)px/g)].map((match) => [match[1], Number(match[2])]),
);

type Rule = { selectors: string[]; body: string };

/**
 * The rules a phone applies, in source order: the top level and the `@media (max-width: 860px)`
 * blocks. Other media (reduced motion, a minimum width) are left out.
 */
function rules(): Rule[] {
  const css = UI.replace(/\/\*[\s\S]*?\*\//g, "");
  const maxWidth = MOBILE_QUERY.replace(/[()]/g, "");
  const parse = (text: string): Rule[] =>
    [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((match) => ({
      selectors: match[1].split(",").map((selector) => selector.trim()),
      body: match[2],
    }));
  const found: Rule[] = [];
  let i = 0;
  while (i < css.length) {
    const open = css.indexOf("{", i);
    if (open < 0) break;
    const prelude = css.slice(i, open).trim();
    if (!prelude.startsWith("@")) {
      const close = css.indexOf("}", open);
      found.push(...parse(css.slice(i, close + 1)));
      i = close + 1;
      continue;
    }
    let depth = 1;
    let j = open + 1;
    for (; j < css.length && depth > 0; j += 1) {
      if (css[j] === "{") depth += 1;
      if (css[j] === "}") depth -= 1;
    }
    if (prelude.startsWith("@media") && prelude.includes(maxWidth)) found.push(...parse(css.slice(open + 1, j - 1)));
    i = j;
  }
  return found;
}

/** The font size in px a declaration block sets (`font:` shorthand or `font-size`), or null. */
function fontSize(body: string): number | null {
  const size = /font-size\s*:\s*([^;]+)/.exec(body)?.[1] ?? /font\s*:\s*[^;]*?\s(var\(--text-[\w-]+\)|\d+(?:\.\d+)?px)\s*\//.exec(body)?.[1];
  if (!size) return null;
  const px = /(\d+(?:\.\d+)?)px/.exec(size);
  if (px) return Number(px[1]);
  const token = /var\((--text-[\w-]+)\)/.exec(size);
  return token ? (tokens.get(token[1]) ?? null) : null;
}

/** What a phone ends up with for the input of class `name`: later rules win, as in the cascade. */
function phoneSize(name: string): number | null {
  let size: number | null = null;
  for (const rule of rules()) {
    // A rule for the bare class, or a state of the same element in a wrapper (`[data-size="phone"] .name`).
    const hits = rule.selectors.some((selector) => selector === `.${name}` || (selector.endsWith(` .${name}`) && !selector.includes(":")));
    const next = hits ? fontSize(rule.body) : null;
    if (next !== null) size = next;
  }
  return size;
}

test("the font-size reader finds both spellings", () => {
  expect(fontSize("font: 400 var(--text-base) / 1.5 var(--font-sans);")).toBe(14);
  expect(fontSize("font: 650 24px / 1.3 var(--font-sans);")).toBe(24);
  expect(fontSize("font-size: 16px;")).toBe(16);
  expect(fontSize("color: red;")).toBeNull();
});

test.each(INPUTS)("%s is at least 16 px on a phone, so iOS does not zoom when it gets the focus", (name) => {
  expect(phoneSize(name)).toBeGreaterThanOrEqual(16);
});
