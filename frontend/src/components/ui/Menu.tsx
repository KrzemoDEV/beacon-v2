import { createContext, useContext, useRef, type KeyboardEvent, type ReactNode } from "react";
import { MoreIcon } from "../icons";
import { Button } from "./Button";
import { ResponsiveOverlay } from "./ResponsiveOverlay";
import { matchTypeahead, useTypeahead } from "./overlay/typeahead";
import type { OverlayTriggerProps } from "./overlay/useOverlayTrigger";

const MenuContext = createContext<{ close: () => void } | null>(null);

const ITEMS = '[role^="menuitem"]:not([aria-disabled="true"])';

/**
 * The ⋯ menu: a button (`aria-haspopup="menu"`) and a list of `MenuItem`s. Arrow keys move
 * between the items (wrapping), Home and End jump, typing a letter jumps to the item that starts
 * with it, Enter or Space runs one, Esc closes and returns the focus to the button, Tab leaves.
 * On a phone it opens as a BottomSheet with the same items.
 *
 * `label` names both the button and the menu ("More actions"). Pass `trigger` for a button that
 * is not the ⋯ icon.
 */
export function Menu({
  label,
  children,
  trigger,
  align = "end",
}: {
  label: string;
  children: ReactNode;
  trigger?: (props: OverlayTriggerProps) => ReactNode;
  align?: "start" | "end";
}) {
  const menu = useRef<HTMLDivElement>(null);
  const type = useTypeahead();

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const items = [...(menu.current?.querySelectorAll<HTMLElement>(ITEMS) ?? [])];
    if (items.length === 0) return;
    const from = items.indexOf(document.activeElement as HTMLElement);
    const last = items.length - 1;
    let to: number | null = null;
    if (event.key === "ArrowDown") to = from >= last ? 0 : from + 1;
    else if (event.key === "ArrowUp") to = from <= 0 ? last : from - 1;
    else if (event.key === "Home") to = 0;
    else if (event.key === "End") to = last;
    else {
      const typed = type(event);
      if (typed !== null) {
        const match = matchTypeahead(
          items.map((item) => item.textContent ?? ""),
          typed,
          from,
        );
        if (match >= 0) to = match;
      }
    }
    if (to === null) return;
    event.preventDefault();
    items[to].focus();
  }

  return (
    <ResponsiveOverlay
      title={label}
      haspopup="menu"
      openOnArrowDown
      align={align}
      width={260}
      trigger={
        trigger ??
        ((props) => (
          <Button {...props} variant="ghost" iconOnly aria-label={label} icon={<MoreIcon />} />
        ))
      }
    >
      {({ close, panelId, sheet }) => (
        <MenuContext.Provider value={{ close }}>
          {/* The items take the focus; the menu routes the arrow keys between them. */}
          <div
            ref={menu}
            id={panelId}
            role="menu"
            aria-label={label}
            tabIndex={-1}
            className="ui-menu"
            data-sheet={sheet || undefined}
            onKeyDown={onKeyDown}
          >
            {children}
          </div>
        </MenuContext.Provider>
      )}
    </ResponsiveOverlay>
  );
}

/**
 * One action of a `Menu`. Choosing it closes the menu, returns the focus to the button, then
 * runs `onSelect`. `destructive` is the red of a consequential action (it still says what it
 * does in words); a disabled item is dimmed, skipped by the arrow keys and does nothing.
 */
export function MenuItem({
  label,
  icon,
  destructive = false,
  disabled = false,
  onSelect,
}: {
  label: string;
  icon?: ReactNode;
  destructive?: boolean;
  disabled?: boolean;
  onSelect: () => void;
}) {
  const menu = useContext(MenuContext);
  return (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-disabled={disabled || undefined}
      className="ui-menu-item"
      data-destructive={destructive || undefined}
      onClick={() => {
        if (disabled) return;
        // Close first: the focus is back on the button before `onSelect` opens a dialog, so that
        // dialog returns the focus to the button too.
        menu?.close();
        onSelect();
      }}
    >
      {icon && <span className="ui-menu-item-icon">{icon}</span>}
      {label}
    </button>
  );
}
