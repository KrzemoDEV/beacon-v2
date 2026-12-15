import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { PlusIcon } from "../icons";

// icons.tsx has no minus.
function MinusIcon() {
  return (
    <svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" aria-hidden="true" focusable="false">
      <path d="M5 12h14" />
    </svg>
  );
}

/**
 * A small whole number with − and + (max attempts, a limit): the two buttons, and between them an
 * input that also takes typing, the Up and Down arrows and (as `inputmode="numeric"`) the number
 * pad on a phone. It is a `spinbutton` with its range announced. The value never leaves
 * `min`..`max`; a button at its limit is `aria-disabled` rather than `disabled`, so the focus is
 * not lost when a press reaches it. The caller owns `value`.
 *
 * While typing, the field keeps what was typed (it can be empty on the way to a new number);
 * `onChange` runs for every typed value that is in range, and leaving the field settles on a
 * number again. It does not announce each change (`aria-live="off"`): the spinbutton's value
 * already is the announcement.
 */
export function NumberStepper({
  label,
  value,
  onChange,
  min,
  max,
  step = 1,
  suffix,
}: {
  /** What is counted ("Max attempts"): the name of the input and, with the verb, of the buttons. */
  label: string;
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step?: number;
  /** A muted phrase after the control ("attempts before it fails"). */
  suffix?: ReactNode;
}) {
  // What the input shows while it is being typed in; null the rest of the time (it shows `value`).
  const [draft, setDraft] = useState<string | null>(null);
  const inputId = useId();
  const clamp = (n: number) => Math.min(max, Math.max(min, n));

  function set(next: number) {
    setDraft(null);
    const clamped = clamp(next);
    if (clamped !== value) onChange(clamped);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowUp") set(value + step);
    else if (event.key === "ArrowDown") set(value - step);
    else return;
    event.preventDefault();
  }

  return (
    <div className="ui-stepper" role="group" aria-label={label} aria-live="off">
      <button
        type="button"
        className="ui-stepper-button"
        aria-label={`Decrease ${label}`}
        aria-controls={inputId}
        aria-disabled={value <= min || undefined}
        onClick={() => set(value - step)}
      >
        <MinusIcon />
      </button>
      <input
        id={inputId}
        className="ui-stepper-input"
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="off"
        role="spinbutton"
        aria-label={label}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        value={draft ?? String(value)}
        onKeyDown={onKeyDown}
        onChange={(event) => {
          const text = event.target.value;
          if (!/^\d*$/.test(text)) return;
          setDraft(text);
          const typed = Number(text);
          if (text !== "" && typed >= min && typed <= max && typed !== value) onChange(typed);
        }}
        onBlur={() => {
          // Settle: an empty or out-of-range text becomes the nearest valid number.
          if (draft === null) return;
          set(draft === "" ? value : Number(draft));
        }}
      />
      <button
        type="button"
        className="ui-stepper-button"
        aria-label={`Increase ${label}`}
        aria-controls={inputId}
        aria-disabled={value >= max || undefined}
        onClick={() => set(value + step)}
      >
        <PlusIcon />
      </button>
      {suffix && <span className="ui-stepper-suffix">{suffix}</span>}
    </div>
  );
}
