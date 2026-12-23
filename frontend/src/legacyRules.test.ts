/// <reference types="vite/client" />

// A `ui-` primitive (styles/ui.css) has the specificity of one class. A legacy rule on a bare
// element (`button:hover`, `input:not(...)`) outranks it as soon as it has a pseudo-class, and
// the views layer outranks the shared one altogether. This is how a hovered primary Button once
// turned dark on dark. These tests keep the legacy rules from reaching the primitives.
const SHEETS = import.meta.glob<string>("./**/*.css", { query: "?raw", import: "default", eager: true });

const CONTROLS = ["button", "input", "select", "textarea"];

/** `text` without its balanced `(...)` groups that follow one of `names` (`:where(` ...). */
function withoutGroups(text: string, names: string[]): string {
  let out = "";
  for (let i = 0; i < text.length; i += 1) {
    const rest = text.slice(i);
    const name = names.find((n) => rest.startsWith(`:${n}(`));
    if (!name) {
      out += text[i];
      continue;
    }
    let depth = 0;
    let j = i + name.length + 1;
    for (; j < text.length; j += 1) {
      if (text[j] === "(") depth += 1;
      if (text[j] === ")") {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    i = j;
  }
  return out;
}

/** Every selector of every rule, one per entry (comma lists split, at-rules skipped). */
function selectors(css: string): string[] {
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const found: string[] = [];
  for (const match of plain.matchAll(/([^{};]+)\{/g)) {
    const prelude = match[1].trim();
    if (prelude.startsWith("@")) continue;
    let depth = 0;
    let current = "";
    for (const char of prelude) {
      if (char === "(" || char === "[") depth += 1;
      if (char === ")" || char === "]") depth -= 1;
      if (char === "," && depth === 0) {
        found.push(current.trim());
        current = "";
      } else current += char;
    }
    found.push(current.trim());
  }
  return found;
}

/** True when the selector is only element names (and pseudo-classes) with a control among them: a bare control rule. */
function isBareControlRule(selector: string): boolean {
  const outside = withoutGroups(selector, ["where"]);
  // :not(.x) still counts as specificity, but it names a class: look at what is left without it.
  const compounds = withoutGroups(outside, ["not", "is", "has"])
    .split(/[\s>+~]+/)
    .filter(Boolean);
  const hasClassOrId = compounds.some((compound) => /[.#]/.test(compound));
  // nosemgrep: detect-non-literal-regexp -- pattern built from code constants or escaped input, no ReDoS surface
  const bare = compounds.some((compound) => CONTROLS.some((name) => new RegExp(`^${name}(?![\\w-])`).test(compound)));
  return bare && !hasClassOrId;
}

test("every legacy rule on a bare control element is inside :where(), so it has no specificity", () => {
  const offenders = Object.entries(SHEETS).flatMap(([file, css]) =>
    selectors(css)
      .filter(isBareControlRule)
      .map((selector) => `${file}: ${selector}`),
  );
  expect(offenders).toEqual([]);
});

test("the guard itself recognises a bare control rule and lets :where() and class rules through", () => {
  expect(isBareControlRule("button:hover")).toBe(true);
  expect(isBareControlRule("input:not([type='checkbox'])")).toBe(true);
  expect(isBareControlRule("button:not(.x)")).toBe(true);
  expect(isBareControlRule(":where(button):hover")).toBe(false);
  expect(isBareControlRule(":where(input:not(.x), select)")).toBe(false);
  expect(isBareControlRule(".card button")).toBe(false);
  expect(isBareControlRule("a:hover")).toBe(false);
});

test("the phone's minimum height leaves the ui- controls to their own size", () => {
  const rule = selectors(SHEETS["./styles/mobile.css"]).find(
    (selector) => selector.includes("button:not(") && selector.includes(".ui-button"),
  );
  expect(rule).toBeDefined();
  for (const control of [".ui-button", ".ui-tab", ".ui-chip", ".ui-switch"]) expect(rule).toContain(control);
});
