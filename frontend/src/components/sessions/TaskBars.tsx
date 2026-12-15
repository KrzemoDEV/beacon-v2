import type { TaskBar } from "../../sessions";

const MAX_HEIGHT_PX = 52;
const MIN_HEIGHT_PX = 6;

/**
 * The bars of the "Tasks by status" tile: one column per status, the count above, the word
 * under it. The bars are a picture: the group says the same in one sentence, and the numbers
 * and words inside are hidden from a screen reader so it is not read twice.
 */
export function TaskBars({ bars }: { bars: TaskBar[] }) {
  const tallest = Math.max(...bars.map((bar) => bar.count), 1);
  const sentence = bars.map((bar) => `${bar.count} ${bar.label.toLowerCase()}`).join(", ");
  return (
    <div role="img" aria-label={`Tasks by status: ${sentence}`} className="sess-bars">
      {bars.map((bar) => {
        const height = bar.count === 0 ? 2 : Math.max(MIN_HEIGHT_PX, (bar.count / tallest) * MAX_HEIGHT_PX);
        return (
          <div key={bar.key} className="sess-bar ui-hue" data-tone={bar.tone} aria-hidden="true">
            <span className="sess-bar-count">{bar.count}</span>
            <span className="sess-bar-fill" style={{ height }} />
            <span className="sess-bar-label">{bar.label}</span>
          </div>
        );
      })}
    </div>
  );
}
