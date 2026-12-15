import { cx, type Tone } from "./tones";

/**
 * A status lamp: a dot (or, with `shape="bar"`, the 3 px bar on the left of a list
 * row) in the hue of its tone. It is decoration: the word it belongs to carries the
 * meaning (never colour alone), so it is `aria-hidden`. The `stale` tone is hollow. `pulse`
 * makes it breathe while the thing it marks is running (working); it stays still with
 * reduced motion.
 */
export function Lamp({
  tone,
  shape = "dot",
  halo = false,
  pulse = false,
  hollow = tone === "stale",
}: {
  tone: Tone | "stale";
  shape?: "dot" | "bar";
  /** The soft ring around the dot that a pill and a status word have. */
  halo?: boolean;
  pulse?: boolean;
  hollow?: boolean;
}) {
  return (
    <span
      className={cx("ui-lamp", "ui-hue")}
      data-tone={tone}
      data-shape={shape}
      data-halo={halo || undefined}
      data-pulse={pulse || undefined}
      data-hollow={hollow || undefined}
      aria-hidden="true"
    />
  );
}
