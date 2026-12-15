import { useCallback, useId, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";

/** Why an overlay closed. Only Esc and the overlay's own actions give the focus back to the trigger. */
export type CloseReason = "escape" | "action" | "outside" | "blur";

/** What `aria-haspopup` says the trigger opens. */
export type Popup = "dialog" | "menu" | "listbox";

/**
 * Spread these on the button that opens the overlay. `Button` passes them on to its `<button>`;
 * a plain `<button {...props}>` works too.
 */
export type OverlayTriggerProps = {
  onClick: (event: MouseEvent<HTMLElement>) => void;
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => void;
  "aria-expanded": boolean;
  /** Set only while open: the element it controls does not exist before that. */
  "aria-controls": string | undefined;
  "aria-haspopup": Popup;
};

/**
 * The open state of an overlay and the props of its trigger, shared by Popover, Menu, Select
 * and ResponsiveOverlay. Controlled (`open` + `onOpenChange`) or not.
 *
 * The anchor is the element that was clicked (`event.currentTarget`), so the trigger does not
 * need to forward a ref. On Esc or an action the focus goes back to it; a click elsewhere or
 * Tab leaving keeps the focus where the user put it.
 */
export function useOverlayTrigger({
  open,
  defaultOpen = false,
  onOpenChange,
  haspopup,
  openOnArrowDown = false,
}: {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  haspopup: Popup;
  /** Menu and Select also open with the Down arrow, as a native `<select>` does. */
  openOnArrowDown?: boolean;
}) {
  const [inner, setInner] = useState(defaultOpen);
  const isOpen = open ?? inner;
  const anchorRef = useRef<HTMLElement | null>(null);
  const panelId = useId();

  const setOpen = useCallback(
    (next: boolean) => {
      setInner(next);
      onOpenChange?.(next);
    },
    [onOpenChange],
  );

  const close = useCallback(
    (reason: CloseReason = "action") => {
      if (reason === "escape" || reason === "action") anchorRef.current?.focus();
      setOpen(false);
    },
    [setOpen],
  );

  const triggerProps: OverlayTriggerProps = {
    onClick: (event) => {
      anchorRef.current = event.currentTarget;
      setOpen(!isOpen);
    },
    onKeyDown: (event) => {
      if (!openOnArrowDown || isOpen || event.key !== "ArrowDown") return;
      event.preventDefault();
      anchorRef.current = event.currentTarget;
      setOpen(true);
    },
    "aria-expanded": isOpen,
    "aria-controls": isOpen ? panelId : undefined,
    "aria-haspopup": haspopup,
  };

  return { open: isOpen, close, anchorRef, panelId, triggerProps };
}
