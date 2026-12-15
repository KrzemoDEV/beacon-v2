import { describeCounts } from "./charts";
import type { Tone } from "./tones";

export type BarSegment = { label: string; count: number; tone: Tone };

/**
 * One stacked bar: its segments are as wide as their counts, in the hue of each status
 * (sessions of a project split by status). It is a picture, so it has a text alternative:
 * `label` and every number in one sentence ("Sessions of billing-api: 2 working, 1 waiting").
 * Segments with a count of 0 are not drawn; with nothing to show the bar is an empty track
 * and the sentence says "none".
 */
export function StackedBar({ label, segments }: { label: string; segments: readonly BarSegment[] }) {
  const shown = segments.filter((segment) => segment.count > 0);
  const sentence = describeCounts(shown);
  return (
    <div
      role="img"
      aria-label={`${label}: ${sentence || "none"}`}
      className="ui-stacked-bar"
      data-empty={shown.length === 0 || undefined}
    >
      {shown.map((segment) => (
        <span
          key={segment.label}
          className="ui-hue"
          data-tone={segment.tone}
          style={{ flex: `${segment.count} 1 0` }}
        />
      ))}
    </div>
  );
}
