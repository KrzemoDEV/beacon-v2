import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import { XIcon } from "../icons";
import { useIsMobile } from "../../useIsMobile";
import { Button, type ButtonVariant } from "./Button";
import { Portal } from "./overlay/Portal";
import { useEscapeKey } from "./overlay/useEscapeKey";
import { useBackDismiss } from "./overlay/useBackDismiss";
import { useFocusTrap } from "./overlay/useFocusTrap";

type Primary = {
  label: string;
  /** What the phone's narrow bar shows instead of `label` ("Create" for "Create task"). */
  shortLabel?: string;
  onClick: () => void;
  /** The signal-yellow `primary` unless the modal only shows something (a secondary "Done"). */
  variant?: ButtonVariant;
  icon?: ReactNode;
  disabled?: boolean;
  /** The request is running: the button keeps its label and ignores clicks (`Button loading`). */
  loading?: boolean;
};

type Props = {
  open: boolean;
  title: string;
  subtitle?: string;
  /**
   * Cancel, the X and Esc all end here. The modal does not close itself: the caller sets `open`
   * to false (and keeps the form's draft or drops it).
   */
  onCancel: () => void;
  /** The one recommended action: also Ctrl/⌘+Enter. */
  primary: Primary;
  cancelLabel?: string;
  /**
   * No Cancel button: the modal has nothing to cancel (Add machine shows a command and ends with
   * "Done"). The X (named "Close") and Esc still end it.
   */
  hideCancel?: boolean;
  /** True while the form holds changes that would be lost. */
  dirty?: boolean;
  /**
   * Asked before a cancel when `dirty`: return true to go on, false to stay. May be async
   * (a confirmation in a Popover or a sheet). Without it a dirty form is cancelled like a clean one.
   */
  confirmDiscard?: () => boolean | Promise<boolean>;
  /** Muted words before the buttons on a desktop ("Ctrl / ⌘ + Enter creates"). */
  shortcutHint?: string;
  /** A second column (assignment, the Markdown help): beside the form on a desktop, under it on a phone. */
  aside?: ReactNode;
  children: ReactNode;
};

function Modal({
  title,
  subtitle,
  onCancel,
  primary,
  cancelLabel = "Cancel",
  hideCancel = false,
  dirty = false,
  confirmDiscard,
  shortcutHint,
  aside,
  children,
}: Omit<Props, "open">) {
  const root = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const phone = useIsMobile();

  const asking = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Esc, Cancel, the X and the browser's Back are the same request: ask first when there is
  // something to lose. While a question is open another one is not asked, and an answer that
  // comes after the modal has gone is dropped.
  function cancel() {
    if (!dirty || !confirmDiscard) {
      onCancel();
      return;
    }
    if (asking.current) return;
    asking.current = true;
    void Promise.resolve(confirmDiscard()).then((go) => {
      asking.current = false;
      if (go && mounted.current) onCancel();
    });
  }

  function runPrimary() {
    if (primary.disabled || primary.loading) return;
    primary.onClick();
  }

  useEscapeKey(cancel);
  useBackDismiss(cancel);
  useFocusTrap(root);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // A held key repeats: the action runs once, for the first press.
    if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey) || event.nativeEvent.isComposing || event.repeat) return;
    // Events from a popover or sheet opened over the modal bubble here through the React tree.
    if (!event.currentTarget.contains(event.target as Node)) return;
    event.preventDefault();
    runPrimary();
  }

  return (
    // The shortcut is a convenience on top of the buttons, which stay the way to do it.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <div
      ref={root}
      className="ui-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      tabIndex={-1}
      data-size={phone ? "phone" : "desktop"}
      onKeyDown={onKeyDown}
    >
      <header className="ui-modal-bar">
        {/* On a phone the X is the Cancel (and says so); beside a Cancel button it is "Close", so no two buttons share a name. */}
        <button type="button" className="ui-modal-close" aria-label={phone && !hideCancel ? cancelLabel : "Close"} onClick={cancel}>
          <XIcon />
        </button>
        <div className="ui-modal-title">
          <h1 id={titleId}>{title}</h1>
          {subtitle && <span className="ui-modal-subtitle">{subtitle}</span>}
        </div>
        <div className="ui-modal-actions">
          {shortcutHint && !phone && <span className="ui-modal-shortcut">{shortcutHint}</span>}
          {/* The X is the phone's Cancel; a second button would crowd the bar. */}
          {!phone && !hideCancel && (
            <Button variant="ghost" onClick={cancel}>
              {cancelLabel}
            </Button>
          )}
          <Button
            variant={primary.variant ?? "primary"}
            size={phone ? "lg" : "md"}
            icon={primary.icon}
            disabled={primary.disabled}
            loading={primary.loading}
            onClick={runPrimary}
          >
            {phone ? (primary.shortLabel ?? primary.label) : primary.label}
          </Button>
        </div>
      </header>
      <div className="ui-modal-scroll" data-overlay-body>
        <div className="ui-modal-body" data-aside={aside ? true : undefined}>
          <div className="ui-modal-main">{children}</div>
          {aside && <aside className="ui-modal-aside">{aside}</aside>}
        </div>
      </div>
    </div>
  );
}

/**
 * A task-sized job that needs the whole screen (New task, Edit project): it covers the app with a
 * bar (X, title, subtitle, Cancel and the one primary action) over a scrolling body with an
 * optional second column. A modal dialog: the page behind does not scroll, Tab stays inside, and
 * the focus returns to the opener. Esc and Cancel cancel (after `confirmDiscard` when the form is
 * `dirty`); Ctrl/⌘+Enter runs the primary action from anywhere in the form, even in a text area.
 * A `disabled` primary action is also disabled for the shortcut.
 *
 * The children exist only while it is open, so a form inside starts fresh; keep a draft above.
 */
export function FullscreenModal({ open, ...modal }: Props) {
  if (!open) return null;
  return (
    <Portal>
      <Modal {...modal} />
    </Portal>
  );
}
