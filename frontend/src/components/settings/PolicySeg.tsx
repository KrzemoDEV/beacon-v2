import type { KeyboardEvent } from "react";
import type { Policy } from "../../api/chat";
import { LockIcon } from "../icons";
import { POLICIES } from "./policy";

/**
 * One action's execution policy as a segmented control: Auto (blue), Confirm (amber), Deny (red).
 * The chosen segment is raised and carries its colour as a lamp; the word is always there, so the
 * choice is never only a colour.
 *
 * It is a `radiogroup`: Tab enters at the chosen option, the arrow keys move the focus between the
 * options and Space or Enter chooses the focused one (every choice is a saved change, so passing
 * over an option must not save it). An option the action may not take (`allowed` lacks it: Auto on
 * the hard floor) is drawn struck through with a lock and is
 * `aria-disabled`, not `disabled`: it stays findable, points at the sentence that explains the
 * floor (`describedBy`) and reports a press (`onLockedPress`, the phone opens a sheet with it).
 * While `disabled` (a save is running) choices are ignored.
 */
export function PolicySeg({
  action,
  value,
  allowed,
  onChange,
  onLockedPress,
  describedBy,
  disabled = false,
  size = "md",
}: {
  action: string;
  value: Policy;
  allowed: readonly Policy[];
  onChange: (policy: Policy) => void;
  onLockedPress?: () => void;
  /** The id of the text that says why an option is locked. */
  describedBy?: string;
  disabled?: boolean;
  /** `lg` is the 44 px, full-width control of a phone. */
  size?: "md" | "lg";
}) {
  function choose(policy: Policy) {
    if (!disabled && policy !== value) onChange(policy);
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (step === 0) return;
    event.preventDefault();
    const radios = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]:not([aria-disabled="true"])')];
    // From a locked option (clicked into) the arrows start from nowhere: Right reaches the first one.
    const from = radios.indexOf(document.activeElement as HTMLElement);
    const to = from === -1 ? (step === 1 ? 0 : radios.length - 1) : (from + step + radios.length) % radios.length;
    // Only the focus moves: Auto -> Deny must not save Confirm on the way. Space or Enter (a click
    // on the focused button) chooses.
    radios[to]?.focus();
  }

  return (
    // The radios take the focus; the group only routes their arrow keys.
    <div
      role="radiogroup"
      aria-label={`Policy for ${action}`}
      aria-busy={disabled || undefined}
      tabIndex={-1}
      className="settings-seg"
      data-size={size}
      data-policy={value}
      onKeyDown={onKeyDown}
    >
      {POLICIES.map(({ value: option, label }) => {
        const locked = !allowed.includes(option);
        return (
          <button
            key={option}
            type="button"
            role="radio"
            aria-checked={option === value}
            aria-disabled={locked || undefined}
            aria-describedby={locked ? describedBy : undefined}
            tabIndex={option === value ? 0 : -1}
            className="settings-seg-option"
            data-policy={option}
            data-locked={locked || undefined}
            onClick={() => (locked ? onLockedPress?.() : choose(option))}
          >
            {locked ? (
              <span className="settings-seg-lock">
                <LockIcon />
              </span>
            ) : (
              <i className="settings-seg-lamp" aria-hidden="true" />
            )}
            {label}
          </button>
        );
      })}
    </div>
  );
}
