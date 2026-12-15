import type { ReactNode } from "react";

/**
 * An on/off setting that takes effect at once (a machine may start sessions, an
 * integration on or off): a track and a knob, then the word On / Off so the state never
 * rests on colour, then the label. It is a real `switch`: the screen reader announces the
 * label and "on" / "off"; the visible word is for the eye. `lg` is the 44 px phone target.
 *
 * It is controlled: the caller owns `checked` and changes it in `onChange`.
 */
export function Switch({
  checked,
  onChange,
  children,
  size = "md",
  disabled = false,
  ...aria
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  /** The label: what the setting is ("Can start sessions"). Without it pass `aria-label`. */
  children?: ReactNode;
  size?: "md" | "lg";
  disabled?: boolean;
  "aria-label"?: string;
}) {
  return (
    <button
      {...aria}
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      className="ui-switch"
      data-size={size}
      onClick={() => onChange(!checked)}
    >
      <span className="ui-switch-track" aria-hidden="true">
        <span className="ui-switch-knob" />
      </span>
      <span className="ui-switch-state" aria-hidden="true">
        {checked ? "On" : "Off"}
      </span>
      {children}
    </button>
  );
}
