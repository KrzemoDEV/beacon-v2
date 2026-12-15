import { formatCount } from "./formatCount";
import { cx, type Tone } from "./tones";

/**
 * A toggle filter (a kind of memory, a search state): a swatch in the kind's hue, the
 * word, a mono count. Several can be on at once, so it is a checkbox: `aria-checked` says
 * whether it is on. The swatch is colour only, the label is the meaning. `lg` is the
 * 44 px target for a phone.
 */
export function FilterChip({
  label,
  count,
  on,
  onChange,
  tone = "neutral",
  size = "md",
}: {
  label: string;
  count?: number;
  on: boolean;
  onChange: (on: boolean) => void;
  tone?: Tone;
  size?: "md" | "lg";
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={on}
      className={cx("ui-chip", "ui-hue")}
      data-tone={tone}
      data-size={size}
      onClick={() => onChange(!on)}
    >
      <span className="ui-chip-swatch" aria-hidden="true" />
      {label}
      {count !== undefined && <span className="ui-chip-count">{formatCount(count)}</span>}
    </button>
  );
}
