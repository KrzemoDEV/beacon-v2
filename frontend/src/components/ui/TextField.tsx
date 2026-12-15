import { useId, type InputHTMLAttributes, type ReactNode, type Ref } from "react";
import { cx } from "./tones";

/** What both `TextField` and `TextArea` take besides the element's own attributes. */
export type FieldProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** A line under the field that says what goes in it. */
  hint?: string;
  /** Replaces the hint when the value is not acceptable; it is also announced (`aria-invalid`). */
  error?: string;
  /**
   * The label is read by a screen reader but not drawn: for a field whose purpose is plain from its
   * place and its placeholder (a reason box beside Accept and Reject). A field always has a label.
   */
  hideLabel?: boolean;
};

/** The field's own note and what the caller already described the control with, as one `aria-describedby`. */
export function describedByBoth(own: string | undefined, theirs: string | undefined): string | undefined {
  return [theirs, own].filter(Boolean).join(" ") || undefined;
}

/**
 * The frame of a labelled field, shared by `TextField` and `TextArea`: the `<label>`, the control
 * (`children`, given the ids it needs) and the hint or error tied to it with `aria-describedby`.
 */
export function Field({
  label,
  hideLabel = false,
  hint,
  error,
  children,
}: Pick<FieldProps, "label" | "hideLabel" | "hint" | "error"> & {
  children: (ids: { inputId: string; describedBy: string | undefined }) => ReactNode;
}) {
  const inputId = useId();
  const noteId = useId();
  const note = error ?? hint;
  return (
    <div className="ui-field" data-invalid={error ? true : undefined}>
      <label htmlFor={inputId} className={cx("ui-field-label", hideLabel && "visually-hidden")}>
        {label}
      </label>
      {children({ inputId, describedBy: note ? noteId : undefined })}
      {note && (
        <span id={noteId} className="ui-field-note" role={error ? "alert" : undefined}>
          {note}
        </span>
      )}
    </div>
  );
}

type TextFieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "size" | "children"> &
  FieldProps & { ref?: Ref<HTMLInputElement> };

/**
 * A labelled single-line field: the label above, the input on the ground tone with a 3:1 edge
 * (the accent ring while focused, red with an error), a hint or an error under it. The label is a
 * real `<label>`; the hint and the error are tied to the input with `aria-describedby`. Any other
 * `input` attribute (`type`, `maxLength`, `autoComplete`, `required`) goes to the input.
 */
export function TextField({ label, hideLabel, value, onChange, hint, error, ref, ...input }: TextFieldProps) {
  return (
    <Field label={label} hideLabel={hideLabel} hint={hint} error={error}>
      {({ inputId, describedBy }) => (
        <input
          {...input}
          ref={ref}
          id={inputId}
          className="ui-field-input"
          value={value}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedByBoth(describedBy, input["aria-describedby"])}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Field>
  );
}
