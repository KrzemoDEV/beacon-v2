import { describeCounts, donutArcs } from "./charts";
import { Legend, LegendRow } from "./Legend";
import { cx, type Tone } from "./tones";

export type DonutSlice = { label: string; count: number; tone: Tone };

// The ring is drawn in a 88 x 88 box: radius 38 and a 10 wide stroke keep it inside.
const RADIUS = 38;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;
const GAP = 2;

/**
 * A small donut with its total in the centre and a legend beside it (lamp, word,
 * count): a breakdown of one total by status (tasks by status). The arcs are as long as
 * their counts.
 *
 * The ring is a picture: its `aria-label` is one sentence with every number ("7 tasks:
 * 2 queued, 3 working, 2 done"), and the legend, which repeats the same, is hidden from
 * assistive technology so nothing is read twice. A custom centre `value` is in the sentence
 * too ("tasks, 92% done: 2 queued ..."), since the centre itself is not read.
 */
export function DonutStat({
  slices,
  label,
  value,
  size = "md",
}: {
  slices: readonly DonutSlice[];
  /** What is counted, in the plural ("tasks"): under the total and in the sentence. */
  label: string;
  /** The centre; the total of the slices when not given. */
  value?: string | number;
  size?: "md" | "sm";
}) {
  const total = slices.reduce((sum, slice) => sum + slice.count, 0);
  const arcs = donutArcs(
    slices.map((slice) => slice.count),
    CIRCUMFERENCE,
    GAP,
  );
  return (
    <div className="ui-donut" data-size={size}>
      <div className="ui-donut-ring">
        <svg viewBox="0 0 88 88" role="img" aria-label={`${value === undefined ? `${total} ${label}` : `${label}, ${value}`}: ${describeCounts(slices) || "none"}`}>
          {/* Arcs start at 12 o'clock and run clockwise. */}
          <g transform="rotate(-90 44 44)">
            <circle className="ui-donut-track" cx="44" cy="44" r={RADIUS} />
            {slices.map((slice, i) =>
              arcs[i].dash > 0 ? (
                <circle
                  key={slice.label}
                  className={cx("ui-donut-arc", "ui-hue")}
                  data-tone={slice.tone}
                  cx="44"
                  cy="44"
                  r={RADIUS}
                  strokeDasharray={`${arcs[i].dash} ${CIRCUMFERENCE - arcs[i].dash}`}
                  strokeDashoffset={-arcs[i].offset}
                />
              ) : null,
            )}
          </g>
        </svg>
        <span className="ui-donut-centre" aria-hidden="true">
          <b className="ui-donut-value">{value ?? total}</b>
          <i className="ui-donut-caption">{label}</i>
        </span>
      </div>
      <div className="ui-donut-legend" aria-hidden="true">
        <Legend>
          {slices.map((slice) => (
            <LegendRow key={slice.label} tone={slice.tone} label={slice.label} count={slice.count} />
          ))}
        </Legend>
      </div>
    </div>
  );
}
