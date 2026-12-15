import type { Ref, TextareaHTMLAttributes } from "react";
import { describedByBoth, Field, type FieldProps } from "./TextField";

type TextAreaProps = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "onChange" | "children"> &
  FieldProps & { ref?: Ref<HTMLTextAreaElement> };

/**
 * `TextField` for several lines (a result note, a review body, a list of tools): the same label,
 * look, hint and error; `rows` sets the height and the person can drag it taller. Any other
 * `textarea` attribute (`maxLength`, `rows`, `required`) goes to the element. For Markdown use
 * `MarkdownEditor`.
 */
export function TextArea({ label, hideLabel, value, onChange, hint, error, rows = 3, ref, ...area }: TextAreaProps) {
  return (
    <Field label={label} hideLabel={hideLabel} hint={hint} error={error}>
      {({ inputId, describedBy }) => (
        <textarea
          {...area}
          ref={ref}
          id={inputId}
          className="ui-field-input"
          data-multiline=""
          rows={rows}
          value={value}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedByBoth(describedBy, area["aria-describedby"])}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Field>
  );
}
