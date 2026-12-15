/**
 * The geometry of a donut: for each count, the length of its arc and where it starts, on a
 * circle of the given circumference. Pure, so a test can check that the arcs are
 * proportional to the counts.
 *
 * `gap` is the space left between two arcs (the design's 2 px). A circle with a single
 * arc has none: it is closed.
 */
export type Arc = { dash: number; offset: number };

export function donutArcs(counts: readonly number[], circumference: number, gap: number): Arc[] {
  const total = counts.reduce((sum, count) => sum + count, 0);
  const shown = counts.filter((count) => count > 0).length;
  let start = 0;
  return counts.map((count) => {
    if (count <= 0 || total <= 0) return { dash: 0, offset: 0 };
    const length = (circumference * count) / total;
    const arc = { dash: shown > 1 ? Math.max(length - gap, 0.5) : length, offset: start };
    start += length;
    return arc;
  });
}

/** "2 queued, 3 working": the slices that have something, for a chart's text alternative. */
export function describeCounts(parts: readonly { label: string; count: number }[]): string {
  return parts
    .filter((part) => part.count > 0)
    .map((part) => `${part.count} ${part.label}`)
    .join(", ");
}
