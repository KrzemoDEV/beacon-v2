import type { CSSProperties, HTMLAttributes, ReactNode } from "react";
import { Lamp } from "./Lamp";
import { cx } from "./tones";

/**
 * The list a run of `FactRow` / `FactStack` sits in: a description list, so a screen
 * reader pairs each label with its value. `labelWidth` (pixels) is the width of the label
 * column of its rows (96 for a `FactRow`, 110 for a `FactStack layout="row"`): a narrow card
 * asks for less so its values keep their room.
 */
export function FactList({
  className,
  style,
  labelWidth,
  ...rest
}: HTMLAttributes<HTMLDListElement> & { labelWidth?: number }) {
  const widthStyle = labelWidth === undefined ? undefined : ({ "--ui-facts-label": `${labelWidth}px` } as CSSProperties);
  return <dl {...rest} style={widthStyle ? { ...widthStyle, ...style } : style} className={cx("ui-facts", className)} />;
}

type FactProps = {
  label: string;
  value: ReactNode;
  /** Paths, IDs, commits: monospaced, wrapping anywhere. */
  mono?: boolean;
  /** A quiet action at the right (Copy). */
  action?: ReactNode;
};

/** One fact in a `FactList`: the label, its value, an optional action (workspace, task details). */
export function FactRow({ label, value, mono = false, action }: FactProps) {
  return (
    <div className="ui-fact" data-mono={mono || undefined}>
      <dt className="ui-fact-label">{label}</dt>
      <dd className="ui-fact-value">{value}</dd>
      {action && <dd className="ui-fact-action">{action}</dd>}
    </div>
  );
}

/**
 * A fact for the KB and settings cards. `layout="row"`: a fixed 110 px label column (the list's `labelWidth`), the
 * value, the action at the right (desktop). `layout="stack"`: the label with the action on
 * one line and the value below, wrapping anywhere (a phone, long paths).
 *
 * `state="on"` / `"off"` draws the value as a lamp plus the word you give it (green and
 * solid for on, grey and hollow for off); the word stays, so the state is never only colour.
 */
export function FactStack({
  label,
  value,
  mono = false,
  action,
  layout = "stack",
  state,
}: FactProps & { layout?: "stack" | "row"; state?: "on" | "off" }) {
  return (
    <div className="ui-fact" data-layout={layout} data-mono={mono || undefined} data-state={state}>
      <dt className="ui-fact-label">{label}</dt>
      <dd className="ui-fact-value">
        {state && <Lamp tone={state === "on" ? "done" : "idle"} hollow={state === "off"} />}
        <span>{value}</span>
      </dd>
      {action && <dd className="ui-fact-action">{action}</dd>}
    </div>
  );
}
