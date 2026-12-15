import { useId, type InputHTMLAttributes, type Ref } from "react";

type TextFieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "size" | "children"> & {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** A line under the field that says what goes in it. */
  hint?: string;
  /** Replaces the hint when the value is not acceptable; it is also announced (`aria-invalid`). */
  error?: string;
  ref?: Ref<HTMLInputElement>;
};

/**
 * A labelled single-line field: the label above, the input on the ground tone with a 3:1 edge
 * (the accent ring while focused, red with an error), a hint or an error under it. The label is a
 * real `<label>`; the hint and the error are tied to the input with `aria-describedby`. Any other
 * `input` attribute (`type`, `maxLength`, `autoComplete`, `required`) goes to the input.
 */
export function TextField({ label, value, onChange, hint, error, ref, ...input }: TextFieldProps) {
  const inputId = useId();
  const noteId = useId();
  const note = error ?? hint;
  return (
    <div className="ui-field" data-invalid={error ? true : undefined}>
      <label htmlFor={inputId} className="ui-field-label">
        {label}
      </label>
      <input
        {...input}
        ref={ref}
        id={inputId}
        className="ui-field-input"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={note ? noteId : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {note && (
        <span id={noteId} className="ui-field-note" role={error ? "alert" : undefined}>
          {note}
        </span>
      )}
    </div>
  );
}
