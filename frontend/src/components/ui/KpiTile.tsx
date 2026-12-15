import { useId, type ReactNode } from "react";
import { cx, type Tone } from "./tones";

/**
 * A headline number of a section: a small label, a tinted icon, the value in large
 * numerals with an optional unit, and a `meta` slot (a breakdown, a status bar, a link).
 * The tone sets the icon's and the meta's accents. It is a labelled group, so a screen
 * reader says what the number belongs to.
 */
export function KpiTile({
  tone = "accent",
  label,
  value,
  unit,
  icon,
  meta,
}: {
  tone?: Tone;
  label: string;
  value: ReactNode;
  unit?: string;
  icon?: ReactNode;
  meta?: ReactNode;
}) {
  const labelId = useId();
  return (
    <div className={cx("ui-kpi", "ui-hue")} data-tone={tone} role="group" aria-labelledby={labelId}>
      <div className="ui-kpi-head">
        <span id={labelId} className="ui-kpi-label">
          {label}
        </span>
        {icon && (
          <span className="ui-kpi-icon" aria-hidden="true">
            {icon}
          </span>
        )}
      </div>
      <div className="ui-kpi-value">
        <span className="ui-kpi-number">{value}</span>
        {unit && <span className="ui-kpi-unit">{unit}</span>}
      </div>
      {meta && <div className="ui-kpi-meta">{meta}</div>}
    </div>
  );
}
