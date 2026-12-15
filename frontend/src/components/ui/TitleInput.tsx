import { useId, type InputHTMLAttributes, type Ref } from "react";
import { useIsMobile } from "../../useIsMobile";

type TitleInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "size" | "children"> & {
  /** What the title is called: Title, Summary. A kicker above the text. */
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: string;
  ref?: Ref<HTMLInputElement>;
};

/**
 * The big title field at the top of a full-screen form: a small label, the text in the title
 * size (smaller on a phone) with a rule under it instead of a box, the placeholder while empty,
 * a hint. One line: it is a name, not a paragraph.
 */
export function TitleInput({ label, value, onChange, hint, placeholder, ref, ...input }: TitleInputProps) {
  const inputId = useId();
  const hintId = useId();
  const phone = useIsMobile();
  return (
    <div className="ui-title-input" data-size={phone ? "phone" : "desktop"}>
      <label htmlFor={inputId} className="ui-title-input-label">
        {label}
      </label>
      <input
        {...input}
        ref={ref}
        id={inputId}
        type="text"
        className="ui-title-input-field"
        value={value}
        placeholder={placeholder ?? label}
        aria-describedby={hint ? hintId : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {hint && (
        <span id={hintId} className="ui-title-input-hint">
          {hint}
        </span>
      )}
    </div>
  );
}
