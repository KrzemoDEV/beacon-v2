import { cx } from "./tones";

export type SkeletonKind = "row" | "card" | "tile";

// Each bone is named by its column ("a", "b", "c") and its line (1, 2): the CSS gives every
// kind its own widths, so one markup serves a list row, a phone card and a KPI tile.
const COLUMNS = [
  { part: "a", lines: ["a1", "a2"] },
  { part: "b", lines: ["b1", "b2"] },
  { part: "c", lines: ["c1", "c2"] },
] as const;

function Bones({ kind }: { kind: SkeletonKind }) {
  return (
    <div className="ui-skeleton" data-kind={kind} aria-hidden="true">
      <span className="ui-skeleton-lamp" />
      {COLUMNS.map((column) => (
        <div key={column.part} className="ui-skeleton-column" data-part={column.part}>
          {column.lines.map((line, i) => (
            <i key={line} className="ui-skeleton-bone" data-w={line} data-thin={i === 1 || undefined} />
          ))}
        </div>
      ))}
      <i className="ui-skeleton-chip" />
    </div>
  );
}

/**
 * A placeholder in the shape of what is coming while a query is pending: a list row, a
 * phone card or a KPI tile; `count` of them (3 to 5 reads as a list). Put them inside the
 * real section card. The bones pulse slowly, and not at all with reduced motion.
 *
 * It is one group with `aria-busy` and one visually hidden label ("Loading sessions"), never the
 * word "Loading..." alone. `className` lays the group out (tiles in a grid). Pass `announce` for a
 * page whose only content is the skeleton, so the label is spoken as a status.
 */
export function Skeleton({
  kind = "row",
  count = 1,
  label,
  className,
  announce = false,
}: {
  kind?: SkeletonKind;
  count?: number;
  /** What is loading, as a sentence: "Loading sessions". */
  label: string;
  className?: string;
  announce?: boolean;
}) {
  return (
    <div role={announce ? "status" : undefined} aria-busy="true" className={cx("ui-skeleton-group", className)} data-kind={kind}>
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: count }, (_, i) => (
        <Bones key={i} kind={kind} />
      ))}
    </div>
  );
}
