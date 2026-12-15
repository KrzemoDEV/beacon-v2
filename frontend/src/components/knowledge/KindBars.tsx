import type { CSSProperties } from "react";
import type { MemoryKind } from "../../api/kb";
import { KIND_BAR_LABEL, KIND_TONE } from "./memory";
import { formatCount } from "../ui";

/**
 * Memory chunks by kind: one bar per kind in the kind's hue, the count above it and the word below.
 * The bars are as tall as the counts. It is a picture, so it has one sentence with every number
 * and the bars themselves are hidden from assistive technology.
 */
export function KindBars({ rows }: { rows: readonly { kind: MemoryKind; total: number }[] }) {
  const max = Math.max(1, ...rows.map((row) => row.total));
  const sentence = rows.map((row) => `${formatCount(row.total)} ${KIND_BAR_LABEL[row.kind].toLowerCase()}`).join(", ");
  return (
    <div role="img" aria-label={`Memory chunks by kind: ${sentence}`} className="pk-bars">
      {rows.map((row) => (
        <div
          key={row.kind}
          className="pk-bar pk-hue"
          data-tone={KIND_TONE[row.kind]}
          style={{ "--share": row.total / max } as CSSProperties}
          aria-hidden="true"
        >
          <span className="pk-bar-count">{formatCount(row.total)}</span>
          <span className="pk-bar-fill" />
          <span className="pk-bar-label">{KIND_BAR_LABEL[row.kind]}</span>
        </div>
      ))}
    </div>
  );
}
