import { useId } from "react";
import { CopyButton } from "../CopyButton";

/**
 * A value someone has to copy exactly (an environment variable, a command, an error to
 * report): the label, the value in mono on the ground tone, wrapping at any character so
 * it never widens a phone, an optional hint (`hintStyle="code"` for a command), and the
 * Copy button. The button is named after the label ("Copy Panel password hash"); "Copied"
 * is announced politely and goes away on its own (`CopyButton`).
 *
 * `copyLabel` puts the button's own words on it ("Copy command"; its name is then exactly that,
 * the group already names the field). `prominent` draws it as the full primary button under the
 * value instead of the small ghost one beside it: for the one value a page exists to hand over.
 */
export function CopyField({
  label,
  value,
  hint,
  hintStyle = "text",
  copyLabel,
  prominent = false,
}: {
  label: string;
  value: string;
  hint?: string;
  hintStyle?: "text" | "code";
  copyLabel?: string;
  prominent?: boolean;
}) {
  const labelId = useId();
  return (
    <div className="ui-copy-field" role="group" aria-labelledby={labelId} data-hint-style={hintStyle} data-prominent={prominent || undefined}>
      <span id={labelId} className="ui-copy-field-label">
        {label}
      </span>
      <div className="ui-copy-field-box">
        <code className="ui-copy-field-value">{value}</code>
        <CopyButton value={value} text={copyLabel} what={copyLabel ? undefined : label} prominent={prominent} />
      </div>
      {hint && <span className="ui-copy-field-hint">{hint}</span>}
    </div>
  );
}
