import {
  Children,
  createContext,
  isValidElement,
  useContext,
  useMemo,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import type { StatusTone } from "./tones";
import { cx } from "./tones";

type Group = {
  /** The chosen value, or null while nothing is chosen. */
  value: string | null;
  /** The one row Tab lands on: the chosen one, else the first. */
  tabbable: string | null;
  choose: (value: string) => void;
};

const GroupContext = createContext<Group | null>(null);

/**
 * A set of `ChoiceRow`s of which exactly one is chosen (move a task to a status, pick a model):
 * a `radiogroup`. Tab enters it once, at the chosen row (or the first); the arrow keys move
 * the choice, Home and End jump. The rows must be its direct children and carry a `value`.
 */
export function ChoiceGroup({
  label,
  value,
  onChange,
  children,
}: {
  /** What is being chosen: the group's accessible name ("Move to"). */
  label: string;
  value: string | null;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  // The rows that can be chosen, in order: from the rows' own props, as they are direct children.
  const enabled = Children.toArray(children).flatMap((child) =>
    isValidElement<{ value?: string; disabled?: boolean }>(child) && child.props.value !== undefined && !child.props.disabled
      ? [child.props.value]
      : [],
  );
  // The one row Tab lands on: the chosen one, else the first that can be chosen.
  const tabbable = value !== null && enabled.includes(value) ? value : (enabled[0] ?? null);
  const group = useMemo<Group>(() => ({ value, tabbable, choose: onChange }), [value, tabbable, onChange]);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const rows = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]:not([aria-disabled="true"])')];
    // From a disabled row (clicked into) the arrows start from nowhere: Down reaches the first row.
    const from = rows.indexOf(document.activeElement as HTMLElement);
    const last = rows.length - 1;
    const to =
      event.key === "ArrowDown" || event.key === "ArrowRight" ? (from >= last ? 0 : from + 1)
      : event.key === "ArrowUp" || event.key === "ArrowLeft" ? (from <= 0 ? last : from - 1)
      : event.key === "Home" ? 0
      : event.key === "End" ? last
      : null;
    if (to === null || rows.length === 0 || enabled.length !== rows.length) return;
    event.preventDefault();
    rows[to].focus();
    // As with native radios, the choice follows the focus. It is the group's choice: a row's
    // `onSelect` is for activating that row, not for passing over it.
    onChange(enabled[to]);
  }

  return (
    <GroupContext.Provider value={group}>
      {/* The radios take the focus; the group only routes their arrow keys. */}
      <div role="radiogroup" aria-label={label} tabIndex={-1} className="ui-choice-group" onKeyDown={onKeyDown}>
        {children}
      </div>
    </GroupContext.Provider>
  );
}

type ChoiceRowProps = {
  label: string;
  /** One line under the label: what choosing it means. */
  description?: string;
  /** A lamp in the option's status hue (with its word, the label). */
  tone?: StatusTone;
  /** Or an icon, passed in like everywhere in `ui`. */
  icon?: ReactNode;
  /** A word after the label for the row that already holds ("now"). */
  mark?: string;
  /**
   * `radio` (default) is one option of a `ChoiceGroup`, or a lone one with `selected`;
   * `menuitem` is an action in a menu or a popover of actions: no radio circle.
   */
  role?: "radio" | "menuitem";
  /** The value this row stands for inside a `ChoiceGroup`. */
  value?: string;
  /** For a radio outside a group; inside one the group decides. */
  selected?: boolean;
  /** A row that does something dangerous (a menu item). */
  destructive?: boolean;
  disabled?: boolean;
  size?: "md" | "sm";
  /** Click, Enter or Space. Inside a group the group's `onChange` also runs. */
  onSelect?: () => void;
};

/**
 * One option: a lamp or icon, a title, a line of description and, as a radio, the circle that
 * fills when chosen. Choosing is not only a colour: the circle fills and the row is `aria-checked`.
 * A disabled row stays focusable (`aria-disabled`) so a keyboard user still finds it, and does nothing.
 */
export function ChoiceRow({
  label,
  description,
  tone,
  icon,
  mark,
  role = "radio",
  value,
  selected,
  destructive = false,
  disabled = false,
  size = "md",
  onSelect,
}: ChoiceRowProps) {
  const group = useContext(GroupContext);
  const inGroup = role === "radio" && group !== null && value !== undefined;
  const checked = inGroup ? group.value === value : (selected ?? false);
  // Roving tabindex inside a group; a menu focuses its items itself, so they never take Tab.
  const tabIndex = role === "menuitem" ? -1 : inGroup ? (group.tabbable === value ? 0 : -1) : 0;

  function activate() {
    if (disabled) return;
    if (inGroup) group.choose(value);
    onSelect?.();
  }

  return (
    <button
      type="button"
      role={role}
      aria-checked={role === "radio" ? checked : undefined}
      aria-disabled={disabled || undefined}
      tabIndex={tabIndex}
      className={cx("ui-choice", "ui-hue")}
      data-tone={tone ?? "neutral"}
      data-size={size}
      data-selected={checked || undefined}
      data-destructive={destructive || undefined}
      onClick={activate}
    >
      {tone ? <span className="ui-choice-lamp" aria-hidden="true" /> : icon && <span className="ui-choice-icon">{icon}</span>}
      <span className="ui-choice-text">
        <span className="ui-choice-label">
          {label}
          {mark && <span className="ui-choice-mark"> · {mark}</span>}
        </span>
        {description && <span className="ui-choice-description">{description}</span>}
      </span>
      {role === "radio" && <span className="ui-choice-radio" aria-hidden="true" />}
    </button>
  );
}
