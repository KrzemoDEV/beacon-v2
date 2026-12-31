import { useRef, type KeyboardEvent } from "react";
import { formatCount } from "./formatCount";
import { cx, type Tone } from "./tones";

export type SegmentedItem = {
  /** What `onChange` reports; unique in the list. */
  value: string;
  label: string;
  /** What a screen reader says for a label that is an abbreviation. It starts with the label ("PL, Polski"). */
  spoken?: string;
  /** How many things the segment shows. It carries the segment's hue. */
  count?: number;
  /** The hue of the dot and the count: what the segment shows (Waiting = amber). Neutral shows no dot. */
  tone?: Tone;
};

/**
 * A filter: a short fixed set of views of one list (All, Working, Waiting ...) on a raised
 * track. It is a radio group, because that is what a filter is: exactly one choice, and no
 * panel that belongs to it. The arrow keys move the choice (Home and End jump), and Tab enters
 * the group once, at the chosen segment. Page tabs that go to other pages are `UnderlineTabs`,
 * and a filter whose options can grow is a Select.
 *
 * The chosen segment is a lighter tone with a 1 px edge, not only a different ink.
 * `fill` stretches the segments over the full width (the phone).
 */
export function SegmentedTabs({
  label,
  items,
  value,
  onChange,
  fill = false,
}: {
  /** What the segments filter: the group's accessible name ("Session status"). */
  label: string;
  items: readonly SegmentedItem[];
  value: string;
  onChange: (value: string) => void;
  fill?: boolean;
}) {
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const chosen = items.findIndex((item) => item.value === value);

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, from: number) {
    // Alt + arrow is the browser's back and forward; Ctrl and Meta belong to the system.
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const last = items.length - 1;
    const next = from === last ? 0 : from + 1;
    const previous = from === 0 ? last : from - 1;
    const to =
      event.key === "ArrowRight" || event.key === "ArrowDown" ? next
      : event.key === "ArrowLeft" || event.key === "ArrowUp" ? previous
      : event.key === "Home" ? 0
      : event.key === "End" ? last
      : null;
    if (to === null) return;
    event.preventDefault();
    buttons.current[to]?.focus();
    onChange(items[to].value);
  }

  return (
    <div role="radiogroup" aria-label={label} className="ui-segmented" data-fill={fill || undefined}>
      {items.map((item, i) => (
        <button
          key={item.value}
          ref={(node) => {
            buttons.current[i] = node;
          }}
          type="button"
          role="radio"
          aria-checked={i === chosen}
          aria-label={item.spoken}
          // Roving tabindex: Tab enters the group once, at the chosen segment.
          tabIndex={i === chosen || (chosen < 0 && i === 0) ? 0 : -1}
          className={cx("ui-tab", "ui-hue")}
          data-tone={item.tone ?? "neutral"}
          onClick={() => onChange(item.value)}
          onKeyDown={(event) => onKeyDown(event, i)}
        >
          <span className="ui-tab-dot" aria-hidden="true" />
          {item.label}
          {item.count !== undefined && <span className="ui-tab-count">{formatCount(item.count)}</span>}
        </button>
      ))}
    </div>
  );
}
