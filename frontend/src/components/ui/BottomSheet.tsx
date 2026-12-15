import { useId, useRef, type ReactNode } from "react";
import { XIcon } from "../icons";
import { Portal } from "./overlay/Portal";
import { useEscapeKey } from "./overlay/useEscapeKey";
import { useFocusTrap } from "./overlay/useFocusTrap";
import { useBackDismiss } from "./overlay/useBackDismiss";

type SheetProps = {
  open: boolean;
  onClose: () => void;
  /** The sheet's heading and, unless `labelledBy` points elsewhere, its accessible name. */
  title: string;
  children: ReactNode;
  /** Pinned under the scrolling body: the action buttons. */
  footer?: ReactNode;
  /** The id of an element that names the dialog better than the title does. */
  labelledBy?: string;
  /** The dialog's own id, for the `aria-controls` of the control that opens it. */
  id?: string;
};

function Sheet({ onClose, title, children, footer, labelledBy, id }: Omit<SheetProps, "open">) {
  const panelRef = useRef<HTMLElement>(null);
  const titleId = useId();

  useEscapeKey(onClose);
  // Back dismisses the sheet (a phone's Back gesture) instead of leaving the page under it.
  useBackDismiss(onClose);
  // Mounted only while open, so the lock and the trap live exactly as long as the sheet; the
  // focus goes back to whatever opened it when it goes.
  useFocusTrap(panelRef);

  return (
    <div className="ui-sheet">
      {/* The scrim is a convenience for a pointer: the keyboard has Esc and the Close button. */}
      {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions */}
      <div className="ui-sheet-scrim" onClick={onClose} />
      <section
        ref={panelRef}
        id={id}
        className="ui-sheet-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy ?? titleId}
        tabIndex={-1}
      >
        <span className="ui-sheet-handle" aria-hidden="true" />
        <header className="ui-sheet-head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="ui-sheet-close" aria-label="Close" onClick={onClose}>
            <XIcon />
          </button>
        </header>
        <div className="ui-sheet-body" data-overlay-body>
          {children}
        </div>
        {footer && <footer className="ui-sheet-footer">{footer}</footer>}
      </section>
    </div>
  );
}

/**
 * The phone's overlay: a sheet that rises over a dimmed page, with a grab handle, a title with
 * Close, a body (a menu, a choice, a composer) and an optional footer. It is a modal dialog:
 * the page behind does not scroll, Tab stays inside, Esc, the scrim and Close dismiss it, and
 * the focus goes back to the control that opened it.
 *
 * Controlled: the caller owns `open`. The children exist only while it is open.
 */
export function BottomSheet({ open, ...sheet }: SheetProps) {
  if (!open) return null;
  return (
    <Portal>
      <Sheet {...sheet} />
    </Portal>
  );
}
