import { useEffect, useRef, type InputHTMLAttributes, type Ref } from "react";
import { SearchIcon } from "../icons";
import { isPageLocked } from "./overlay/pageLock";
import { useIsMobile } from "../../useIsMobile";

type SearchFieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "type" | "size" | "placeholder"> & {
  value: string;
  onChange: (value: string) => void;
  /** The field's accessible name ("Search tasks"): it has no visible label, the magnifier says what it is. */
  label?: string;
  placeholder?: string;
  /**
   * A key that jumps to the field from anywhere on the page ("/"), shown as a hint on a desktop.
   * It does nothing while the user is typing in a field.
   */
  shortcut?: string;
  /** Fills the width left in its row or container instead of the default 260 px. */
  block?: boolean;
  ref?: Ref<HTMLInputElement>;
};

/**
 * A search box for a toolbar or the top of a list: magnifier, the typed text (it shows
 * "Search" while empty) and, on a desktop, the key that focuses it. On a phone it is full width
 * and 44 px tall. Any other `input` attribute (`role`, `aria-*`, `autoFocus`) goes to the input,
 * which is how a Select makes it its combobox.
 */
export function SearchField({
  value,
  onChange,
  label = "Search",
  placeholder = "Search",
  shortcut,
  block = false,
  ref,
  ...input
}: SearchFieldProps) {
  const own = useRef<HTMLInputElement | null>(null);
  const phone = useIsMobile();

  useEffect(() => {
    if (!shortcut) return;
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target;
      const typing =
        target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      if (event.key !== shortcut || typing || event.ctrlKey || event.metaKey || event.altKey) return;
      // A modal is open: the page this field is on is behind it (unless the field is in the overlay).
      if (isPageLocked() && !own.current?.closest("#overlay-root")) return;
      event.preventDefault();
      own.current?.focus();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [shortcut]);

  return (
    <label className="ui-search" data-size={phone ? "phone" : "desktop"} data-block={block || undefined}>
      <span className="visually-hidden">{label}</span>
      <SearchIcon />
      <input
        {...input}
        ref={(node) => {
          own.current = node;
          if (typeof ref === "function") ref(node);
          else if (ref) ref.current = node;
        }}
        type="search"
        aria-keyshortcuts={shortcut}
        className="ui-search-input"
        value={value}
        placeholder={placeholder}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => onChange(event.target.value)}
      />
      {shortcut && (
        <kbd className="ui-search-key" aria-hidden="true">
          {shortcut}
        </kbd>
      )}
    </label>
  );
}
