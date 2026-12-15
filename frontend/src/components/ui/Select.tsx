import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { CheckIcon, ChevronDownIcon } from "../icons";
import { useIsMobile } from "../../useIsMobile";
import { ResponsiveOverlay } from "./ResponsiveOverlay";
import { SearchField } from "./SearchField";
import { matchTypeahead, useTypeahead } from "./overlay/typeahead";
import type { OverlayTriggerProps } from "./overlay/useOverlayTrigger";
import { cx, type StatusTone } from "./tones";

/** The lamp of an option that is a status: any status hue, the hollow "stale", or the signal. */
export type SelectTone = StatusTone | "stale" | "accent";

export type SelectItem = {
  value: string;
  label: string;
  /** A muted second word: the project's name, "2 waiting". */
  meta?: string;
  /** What needs you in this option, in the signal colour. */
  count?: number;
  tone?: SelectTone;
  /** Options with the same `group` that follow each other sit under one heading. */
  group?: string;
  disabled?: boolean;
};

/**
 * One row of a Select's list: the check of the chosen one, an optional lamp, the label, a
 * muted meta and a count. It is an `option`; the Select moves the "active" mark (arrow keys, the
 * pointer) and chooses, since the focus stays on the search field or the list itself.
 */
export function SelectOption({
  id,
  item,
  selected,
  active,
  size,
  onChoose,
  onHover,
}: {
  id: string;
  item: SelectItem;
  selected: boolean;
  active: boolean;
  size: "desktop" | "phone";
  onChoose: () => void;
  onHover: () => void;
}) {
  return (
    // The keys are handled by the listbox that holds the options (the focus never rests on one).
    // eslint-disable-next-line jsx-a11y/click-events-have-key-events
    <div
      id={id}
      role="option"
      tabIndex={-1}
      aria-selected={selected}
      aria-disabled={item.disabled || undefined}
      className={cx("ui-option", "ui-hue")}
      data-tone={item.tone ?? "none"}
      data-size={size}
      data-active={active || undefined}
      // Keep the focus on the search field or the list: the press must not move it.
      onMouseDown={(event) => event.preventDefault()}
      onMouseMove={onHover}
      onClick={() => {
        if (!item.disabled) onChoose();
      }}
    >
      <span className="ui-option-check" aria-hidden="true">
        <CheckIcon />
      </span>
      {item.tone && <span className="ui-option-lamp" aria-hidden="true" />}
      <span className="ui-option-text">
        <span className="ui-option-label">{item.label}</span>
        {item.meta && <span className="ui-option-meta">{item.meta}</span>}
      </span>
      {item.count !== undefined && <span className="ui-option-count">{item.count}</span>}
    </div>
  );
}

const SEARCH_FROM = 8;

type SelectProps = {
  /** What is being chosen ("Project"): shown before the value, and the name of the list. */
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly SelectItem[];
  /** Show a search field above the list. By default when there are many options. */
  searchable?: boolean;
  /** A muted line under the list ("12 projects · type to filter"). */
  footer?: string;
  /** The heading of the overlay; defaults to the label. */
  title?: string;
  /** Not available (nothing to choose yet): the button is dimmed, cannot be focused or opened. */
  disabled?: boolean;
  /**
   * The label is drawn above the button, as a form field's is, and the button shows only the value
   * (it fills its container). Its name is still "label value". For a column of fields (an assignment
   * form); the default one-line "Label · value" is for a toolbar.
   */
  stacked?: boolean;
  /** The button fills its container (a toolbar on a phone) instead of being as wide as its value. A phone's button always does. */
  block?: boolean;
};

/**
 * A filter or a choice whose options can grow (project, machine, model, status): a button that
 * reads "Label · value" and opens a listbox, as a Popover under it on a desktop and a BottomSheet
 * on a phone. Controlled: `value` and `onChange`.
 *
 * The button is `aria-haspopup="listbox"` with `aria-expanded`. In the list the arrow keys move
 * the highlight (wrapping), Home and End jump, Enter (and Space, when there is no search field)
 * choose, typing a letter jumps to the option that starts with it (or filters, with a search
 * field), Esc closes and returns the focus to the button. The focus stays on the list (or the
 * search field) and `aria-activedescendant` names the highlighted option.
 */
export function Select({
  label,
  value,
  onChange,
  options,
  searchable,
  footer,
  title,
  block = false,
  disabled = false,
  stacked = false,
}: SelectProps) {
  const phone = useIsMobile();
  const selected = options.find((option) => option.value === value);
  const overlay = (
    <ResponsiveOverlay
      title={title ?? label}
      haspopup="listbox"
      openOnArrowDown
      width={360}
      trigger={(props) => (
        <SelectButton
          {...props}
          label={label}
          selected={selected}
          phone={phone}
          block={block || stacked}
          stacked={stacked}
          disabled={disabled}
        />
      )}
    >
      {({ close, panelId, sheet }) => (
        <Listbox
          id={panelId}
          label={label}
          options={options}
          value={value}
          searchable={searchable ?? options.length > SEARCH_FROM}
          footer={footer}
          sheet={sheet}
          onPick={(next) => {
            onChange(next);
            close();
          }}
        />
      )}
    </ResponsiveOverlay>
  );
  if (!stacked) return overlay;
  return (
    <div className="ui-field">
      {/* Drawn label; the button's own (hidden) one names it, so it is not read twice. */}
      <span className="ui-field-label" aria-hidden="true">
        {label}
      </span>
      {overlay}
    </div>
  );
}

function SelectButton({
  label,
  selected,
  phone,
  block,
  stacked,
  disabled,
  ...trigger
}: OverlayTriggerProps & {
  label: string;
  selected: SelectItem | undefined;
  phone: boolean;
  block: boolean;
  stacked: boolean;
  disabled: boolean;
}) {
  return (
    <button
      {...trigger}
      type="button"
      disabled={disabled}
      className={cx("ui-select", "ui-hue")}
      data-tone={selected?.tone ?? "none"}
      data-size={phone ? "phone" : "desktop"}
      data-block={block || undefined}
      data-state={trigger["aria-expanded"] ? "open" : "rest"}
    >
      <span className={cx("ui-select-label", stacked && "visually-hidden")}>{label}</span>
      {selected?.tone && <span className="ui-select-lamp" aria-hidden="true" />}
      <span className="ui-select-value">{selected?.label ?? ""}</span>
      {selected?.count !== undefined && <span className="ui-select-count">{selected.count}</span>}
      <span className="ui-select-chevron" aria-hidden="true">
        <ChevronDownIcon />
      </span>
    </button>
  );
}

function matches(item: SelectItem, query: string): boolean {
  const wanted = query.trim().toLowerCase();
  return wanted === "" || item.label.toLowerCase().includes(wanted) || (item.meta ?? "").toLowerCase().includes(wanted);
}

function Listbox({
  id,
  label,
  options,
  value,
  searchable,
  footer,
  sheet,
  onPick,
}: {
  id: string;
  label: string;
  options: readonly SelectItem[];
  value: string;
  searchable: boolean;
  footer?: string;
  sheet: boolean;
  onPick: (value: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState<string | null>(value);
  const type = useTypeahead();
  const base = useId();

  const visible = options.filter((option) => matches(option, query));
  const enabled = visible.filter((option) => !option.disabled);
  // The highlight can point at an option the search has filtered out: fall back to the first one left.
  const active = enabled.find((option) => option.value === highlight) ?? enabled[0];
  const optionId = (item: SelectItem) => `${base}-${options.indexOf(item)}`;

  const activeId = active && optionId(active);
  // Only a highlight that came from the keyboard scrolls the list: under a still pointer the list
  // would otherwise creep, each hover scrolling the next half-visible option into view.
  const byKeyboard = useRef(false);
  // The list holds the focus unless a search field does: always on a phone, where the keyboard would cover it.
  const listHoldsFocus = !searchable || sheet;
  useEffect(() => {
    // `scrollIntoView` is missing in jsdom.
    if (activeId && byKeyboard.current) document.getElementById(activeId)?.scrollIntoView?.({ block: "nearest" });
    byKeyboard.current = false;
  }, [activeId]);

  function move(to: number) {
    const next = enabled[to];
    if (next) setHighlight(next.value);
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // The Enter that ends an IME composition belongs to the composition.
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    byKeyboard.current = true;
    const from = active ? enabled.indexOf(active) : -1;
    const last = enabled.length - 1;
    // In the search field Home, End and the space belong to the text (Home and End only once
    // there is some); on the list itself they are navigation and a choice.
    const inField = event.target instanceof HTMLInputElement;
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        move(from >= last ? 0 : from + 1);
        return;
      case "ArrowUp":
        event.preventDefault();
        move(from <= 0 ? last : from - 1);
        return;
      case "Home":
      case "End":
        if (inField && query !== "") return;
        event.preventDefault();
        move(event.key === "Home" ? 0 : last);
        return;
      case "Enter":
        event.preventDefault();
        if (active) onPick(active.value);
        return;
    }
    if (inField) return;
    const typed = type(event);
    if (typed === null) {
      if (event.key === " " && active) {
        event.preventDefault();
        onPick(active.value);
      }
      return;
    }
    event.preventDefault();
    const match = matchTypeahead(
      enabled.map((option) => option.label),
      typed,
      from,
    );
    if (match >= 0) move(match);
  }

  const sections: { group: string | undefined; items: SelectItem[] }[] = [];
  for (const item of visible) {
    const last = sections[sections.length - 1];
    if (last && last.group === item.group) last.items.push(item);
    else sections.push({ group: item.group, items: [item] });
  }

  const size = sheet ? "phone" : "desktop";
  const row = (item: SelectItem) => (
    <SelectOption
      key={item.value}
      id={optionId(item)}
      item={item}
      selected={item.value === value}
      active={item === active}
      size={size}
      onChoose={() => onPick(item.value)}
      onHover={() => {
        byKeyboard.current = false;
        if (!item.disabled) setHighlight(item.value);
      }}
    />
  );

  return (
    // The keys of the list and of its search field are handled here, once.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div className="ui-select-panel" onKeyDown={onKeyDown}>
      {searchable && (
        <SearchField
          value={query}
          onChange={setQuery}
          label={`Search ${label.toLowerCase()}`}
          placeholder="Search"
          role="combobox"
          aria-expanded="true"
          aria-controls={id}
          aria-autocomplete="list"
          aria-activedescendant={activeId}
          data-autofocus={sheet ? undefined : true}
        />
      )}
      <div
        id={id}
        role="listbox"
        aria-label={label}
        tabIndex={listHoldsFocus ? 0 : -1}
        aria-activedescendant={listHoldsFocus ? activeId : undefined}
        className="ui-listbox"
        data-autofocus={listHoldsFocus ? true : undefined}
      >
        {sections.map((section, i) =>
          section.group ? (
            <div key={`${section.group}-${i}`} role="group" aria-label={section.group} className="ui-option-group">
              <span className="ui-option-heading" aria-hidden="true">
                {section.group}
              </span>
              {section.items.map(row)}
            </div>
          ) : (
            section.items.map(row)
          ),
        )}
        {visible.length === 0 && (
          <p className="ui-option-empty" role="status">
            Nothing matches “{query.trim()}”.
          </p>
        )}
      </div>
      {footer && <p className="ui-select-footer">{footer}</p>}
    </div>
  );
}
