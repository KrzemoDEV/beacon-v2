import { useId } from "react";
import type { AuditRow } from "../../api/audit";
import { ago } from "../../sessions";
import { formatLogTime, formatStamp, typedTarget } from "./auditFormat";
import { CopyButton } from "../CopyButton";
import { FactList, FactRow, Lamp, type Tone } from "../ui";
import { ActorTag } from "./ActorTag";

/** The columns of the desktop table, in order: the header row and `AuditLogRow` agree on them. */
export const AUDIT_COLUMNS = ["Outcome", "Time", "Actor", "Action", "Target", "Details", "ID"] as const;

// An outcome is a lamp and its word. A routine "ok" is quiet (a green lamp, a muted word): the
// page is about the rows that are not. The server's outcomes are ok, denied, error and
// refused; any other word reads as idle.
function outcomeTone(outcome: string): Tone {
  switch (outcome) {
    case "ok":
      return "done";
    case "error":
      return "error";
    case "denied":
    case "refused":
      return "waiting";
    default:
      return "idle";
  }
}

/**
 * One audit entry. `layout="row"` is a line of the desktop table (a `row` of cells: outcome, time,
 * actor, action, target, details, id); `"card"` is the phone's two-line card (a list item).
 *
 * The long cells (target, details) are cut with an ellipsis and carry their full text in the
 * tooltip; the action is a button that opens the entry's full text under it, with a Copy for each
 * value, which is what a phone (no tooltip) has. Details are the readable line the server wrote
 * ("wrong password"); a row written before details existed shows its short digest instead.
 */
export function AuditLogRow({
  entry,
  layout,
  now,
  expanded,
  onToggle,
}: {
  entry: AuditRow;
  layout: "row" | "card";
  /** Epoch milliseconds, to word the time. */
  now: number;
  expanded: boolean;
  onToggle: () => void;
}) {
  const fullId = useId();
  const row = layout === "row";
  const cell = row ? "cell" : undefined;
  const target = typedTarget(entry.action, entry.target);
  const shownDetail = entry.detail ?? entry.payload_digest;
  const stamp = formatStamp(entry.at);
  // A card is narrow: "3 min" rather than a clock, and the clock is in the tooltip.
  const time = row ? formatLogTime(entry.at, new Date(now)) : ago(entry.at, now);

  return (
    <div
      role={row ? "row" : "listitem"}
      className="audit-entry ui-hue"
      data-layout={layout}
      data-outcome={entry.outcome}
      data-tone={outcomeTone(entry.outcome)}
      data-expanded={expanded || undefined}
    >
      <div role={cell} className="audit-entry-outcome">
        <Lamp tone={outcomeTone(entry.outcome)} />
        {entry.outcome}
      </div>
      <div role={cell} className="audit-entry-time">
        <time dateTime={entry.at} title={stamp}>
          {time}
        </time>
      </div>
      <div role={cell} className="audit-entry-actor">
        <ActorTag kind={entry.actor_kind} id={entry.actor_id} />
      </div>
      <div role={cell} className="audit-entry-action">
        <button type="button" className="audit-entry-toggle" aria-expanded={expanded} aria-controls={fullId} onClick={onToggle}>
          {entry.action}
        </button>
      </div>
      <div role={cell} className="audit-entry-target" title={target ?? undefined}>
        {target ?? "—"}
      </div>
      <div role={cell} className="audit-entry-detail" title={shownDetail ?? undefined}>
        {shownDetail}
      </div>
      <div role={cell} className="audit-entry-id">
        #{entry.id}
      </div>
      {expanded && (
        <div role={cell} aria-colspan={row ? AUDIT_COLUMNS.length : undefined} id={fullId} className="audit-entry-full">
          <FactList>
            <FactRow label="Entry" mono value={`#${entry.id} · ${stamp}`} />
            <FactRow label="Actor" mono value={`${entry.actor_kind}:${entry.actor_id}`} />
            {entry.target && (
              <FactRow
                label="Target"
                mono
                value={target}
                action={<CopyButton value={entry.target} what="target" />}
              />
            )}
            {entry.detail && (
              <FactRow label="Details" value={entry.detail} action={<CopyButton value={entry.detail} what="details" />} />
            )}
            {entry.payload_digest && (
              <FactRow
                label="Digest"
                mono
                value={entry.payload_digest}
                action={<CopyButton value={entry.payload_digest} what="digest" />}
              />
            )}
          </FactList>
        </div>
      )}
    </div>
  );
}
