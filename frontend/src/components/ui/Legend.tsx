import type { ReactNode } from "react";
import { Lamp } from "./Lamp";
import type { Tone } from "./tones";

/** The list a run of `LegendRow` sits in. */
export function Legend({ children }: { children: ReactNode }) {
  return <ul className="ui-legend">{children}</ul>;
}

/**
 * One line of a chart legend: a lamp in the category's hue, the word, and the count at
 * the right in a mono column so the rows line up. For a DonutStat or any KPI breakdown.
 */
export function LegendRow({ tone = "neutral", label, count }: { tone?: Tone; label: string; count: number | string }) {
  return (
    <li className="ui-legend-row">
      <Lamp tone={tone} />
      <span className="ui-legend-label">{label}</span>
      <span className="ui-legend-count">{count}</span>
    </li>
  );
}
