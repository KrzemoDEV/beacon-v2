/// <reference types="vite/client" />

// Every stylesheet of the panel, as text. A `var(--x)` of a property nobody declares
// is silently "unset" in a browser (no error, a missing colour), so this is the check.
const SHEETS = import.meta.glob<string>("./**/*.css", { query: "?raw", import: "default", eager: true });

/** The CSS without its comments, which mention custom properties in prose. */
function code(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/** The custom properties a stylesheet declares (`--x: ...;`), anywhere: :root or a rule's own. */
function declared(css: string): string[] {
  return [...code(css).matchAll(/(?<![\w-])(--[\w-]+)\s*:/g)].map((match) => match[1]);
}

/** The custom properties a stylesheet reads (`var(--x)`). */
function used(css: string): string[] {
  return [...code(css).matchAll(/var\(\s*(--[\w-]+)/g)].map((match) => match[1]);
}

/** The `:root` declarations of styles.css as name -> value, lower-cased and on one line. */
function rootValues(): Map<string, string> {
  const css = code(SHEETS["./styles.css"]);
  const block = /:root\s*\{([^}]*)\}/.exec(css);
  if (!block) throw new Error("styles.css has no :root block");
  const values = new Map<string, string>();
  for (const match of block[1].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    values.set(match[1], match[2].replace(/\s+/g, " ").trim().toLowerCase());
  }
  return values;
}

test("the panel's stylesheets are found", () => {
  expect(Object.keys(SHEETS)).toEqual(expect.arrayContaining(["./styles.css", "./styles/sessions.css", "./styles/ui.css"]));
});

// A custom property is visible to a rule when styles.css declares it (the :root tokens, and the
// properties of its shared classes such as `.task-review { --tone }`, which every view builds on) or
// when the rule's own stylesheet sets it (`.st-working { --tone: ... }`, `.ui-hue { --hue: ... }`). A
// property that only some other view's file declares is a coincidence that breaks when that file changes.
test("a stylesheet reads only the shared custom properties and the ones it sets itself", () => {
  const shared = new Set(declared(SHEETS["./styles.css"]));
  const unknown = Object.entries(SHEETS).flatMap(([file, css]) => {
    const own = new Set(declared(css));
    return used(css)
      .filter((name) => !shared.has(name) && !own.has(name))
      .map((name) => `${file}: ${name}`);
  });
  expect(unknown).toEqual([]);
});

// The components write var(--...) in a style attribute or a string now and then.
const SOURCES = import.meta.glob<string>(["./**/*.{ts,tsx}", "!./**/*.test.*", "!./api/schema.d.ts"], {
  query: "?raw",
  import: "default",
  eager: true,
});

test("no component reads a custom property that :root does not declare", () => {
  const root = new Set(rootValues().keys());
  const unknown = Object.entries(SOURCES).flatMap(([file, text]) =>
    used(text)
      .filter((name) => !root.has(name))
      .map((name) => `${file}: ${name}`),
  );
  expect(unknown).toEqual([]);
});
