/// <reference types="vite/client" />

// Contrast of the colours that carry meaning (WCAG 2.x): the hues read as text (a status word, a lamp's
// label, a section name) must reach 4.5:1 on every surface they sit on, the tinted ones included, and the
// selected segment of a filter must be told from its track at 3:1 (non-text). The numbers come from the
// stylesheets, so a token or a rule that drifts fails here, not in someone's eyes.
const SHEETS = import.meta.glob<string>("./**/*.css", { query: "?raw", import: "default", eager: true });

const code = (css: string) => css.replace(/\/\*[\s\S]*?\*\//g, "");

/** `--color-x: #rrggbb` of the :root block of styles.css. */
function tokens(): Map<string, string> {
  const root = /:root\s*\{([^}]*)\}/.exec(code(SHEETS["./styles.css"]));
  if (!root) throw new Error("styles.css has no :root block");
  return new Map([...root[1].matchAll(/(--color-[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
}

type Rgb = [number, number, number];
const rgb = (hex: string): Rgb => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as Rgb;
const channel = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const luminance = ([r, g, b]: Rgb) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
export function ratio(a: Rgb, b: Rgb): number {
  const [x, y] = [luminance(a), luminance(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}
/** `color-mix(in srgb, top share%, bottom)`. */
const mix = (top: Rgb, share: number, bottom: Rgb): Rgb => top.map((c, i) => c * share + bottom[i] * (1 - share)) as Rgb;

const SURFACES = ["ground", "rail", "surface", "raised", "overlay"];
/** The hues a status word, a lamp's label or a section name is written in. */
const HUES = ["working", "ready", "waiting", "error", "done", "idle", "review", "accent", "sessions", "tasks", "machines", "projects", "chat"];
/** The strongest tint of a hue that hue-coloured text sits on (a pill's 12 %, a tag's 13 %, a hover's 14 %). */
const TINT = 0.14;
const MIN_TEXT = 4.5;
const MIN_NON_TEXT = 3;

test("the contrast function agrees with the WCAG reference values", () => {
  expect(ratio(rgb("#ffffff"), rgb("#000000"))).toBeCloseTo(21, 1);
  expect(ratio(rgb("#777777"), rgb("#ffffff"))).toBeCloseTo(4.48, 1);
});

test("every status and section hue is 4.5:1 as text on every surface, bare and under its own tint", () => {
  const t = tokens();
  const low = HUES.flatMap((hue) =>
    SURFACES.flatMap((surface) => {
      const text = rgb(t.get(`--color-${hue}`)!);
      const ground = rgb(t.get(`--color-${surface}`)!);
      return [
        { what: `${hue} on ${surface}`, value: ratio(text, ground) },
        { what: `${hue} on ${surface} + ${TINT * 100}% ${hue}`, value: ratio(text, mix(text, TINT, ground)) },
      ];
    }),
  )
    .filter(({ value }) => value < MIN_TEXT)
    .map(({ what, value }) => `${what}: ${value.toFixed(2)}`);
  expect(low).toEqual([]);
});

test("hue text never sits on a stronger tint than the one the check above allows", () => {
  const offenders = Object.entries(SHEETS).flatMap(([file, css]) =>
    [...code(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .filter(([, selector, body]) => /(^|[;\s])color:\s*var\(--hue\)/.test(body) && !/icon/.test(selector))
      .flatMap(([, selector, body]) =>
        [...body.matchAll(/background:[^;]*color-mix\(in srgb,\s*var\(--hue\)\s*(\d+)%/g)]
          .filter((m) => Number(m[1]) > TINT * 100)
          .map((m) => `${file}: ${selector.trim().replace(/\s+/g, " ")} ${m[1]}%`),
      ),
  );
  expect(offenders).toEqual([]);
});

test("the selected segment is told from its track by a 3:1 boundary", () => {
  const t = tokens();
  const ui = code(SHEETS["./styles/ui.css"]);
  const rule = (selector: string) => {
    const found = [...ui.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(([, s]) => s.split(",").map((x) => x.trim()).includes(selector));
    if (!found) throw new Error(`ui.css has no rule for ${selector}`);
    return found[2];
  };
  const token = (body: string, property: RegExp) => {
    const name = property.exec(body)?.[1];
    if (!name) throw new Error(`no ${property} in ${body}`);
    return rgb(t.get(`--color-${name}`)!);
  };
  const track = token(rule(".ui-segmented"), /background:\s*var\(--color-(\w+)\)/);
  const selected = rule('.ui-tab[aria-checked="true"]');
  const fill = token(selected, /background:\s*var\(--color-(\w+)\)/);
  // The boundary: a 1 px inset line in a token, which must be seen against the track outside it and the fill inside it.
  const edge = token(selected, /inset 0 0 0 1px var\(--color-([\w-]+)\)/);
  expect(ratio(edge, track)).toBeGreaterThanOrEqual(MIN_NON_TEXT);
  expect(ratio(edge, fill)).toBeGreaterThanOrEqual(MIN_NON_TEXT);
});
