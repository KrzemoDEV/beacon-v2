import {
  useId,
  useEffect,
  useLayoutEffect,
  useRef,
  type CSSProperties,
  type FocusEvent,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { Portal } from "./overlay/Portal";
import { placePopover, type Align, type Placement } from "./overlay/position";
import { useEscapeKey } from "./overlay/useEscapeKey";
import { tabbables, useFocusTrap } from "./overlay/useFocusTrap";
import { useOverlayScope } from "./overlay/OverlayScope";
import { useOutsideDismiss } from "./overlay/useOutsideDismiss";
import { useOverlayTrigger, type CloseReason, type OverlayTriggerProps } from "./overlay/useOverlayTrigger";
import { cx } from "./tones";

/** What the panel draws; the surface only places and dismisses it. */
type PanelContent = {
  /** The heading line; without it name the panel with `label`. */
  title?: string;
  /** Muted words at the end of the heading line ("Esc closes"). */
  hint?: string;
  /** The panel's accessible name when it has no `title`. */
  label?: string;
  children: ReactNode;
  footer?: ReactNode;
};

type SurfaceProps = PanelContent & {
  anchorRef: RefObject<HTMLElement | null>;
  onClose: (reason: CloseReason) => void;
  /** The panel's id, for the trigger's `aria-controls`. */
  id?: string;
  /** `dialog` (default) is a panel with a heading; `none` is a bare surface that the content names itself (a menu, a listbox). */
  role?: "dialog" | "none";
  placement?: Placement;
  align?: Align;
  /** Preferred width in px; never wider than the window. */
  width?: number;
  className?: string;
};

const POPOVER_WIDTH = 400;

function viewportRect(anchor: HTMLElement | null) {
  if (anchor) return anchor.getBoundingClientRect();
  // Opened without a click (a controlled `open`): hang it from the top middle of the window.
  const middle = window.innerWidth / 2;
  return { top: 0, bottom: 0, left: middle, right: middle };
}

/**
 * The positioned, dismissable panel of a Popover: drawn in the overlay root next to its anchor,
 * flipped above when there is no room below and kept inside the window (`placePopover`),
 * re-placed on resize and scroll. It is not modal: no scrim, the page stays usable. It closes
 * on Esc, on a press outside, and when the focus leaves it.
 */
export function PopoverSurface({
  anchorRef,
  onClose,
  id,
  role = "dialog",
  placement = "below",
  align = "start",
  width = POPOVER_WIDTH,
  className,
  title,
  hint,
  label,
  children,
  footer,
}: SurfaceProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useEscapeKey(() => onClose("escape"));
  const { contains, Scope, register } = useOverlayScope(panelRef);
  const insideOrAnchor = (node: Node) => contains(node) || !!anchorRef.current?.contains(node);
  useOutsideDismiss(insideOrAnchor, () => onClose("outside"));
  // Not a trap: a popover does not hold the focus. Focus goes in, and `onClose` decides where it
  // returns (to the trigger on Esc and on an action, nowhere when the user went elsewhere).
  useFocusTrap(panelRef, true, { modal: false, restore: false });

  // The latest `onClose` for the effects below, which must not re-run when it changes.
  const closing = useRef(onClose);
  useEffect(() => {
    closing.current = onClose;
  });

  // The trigger can go away while the popover is open (its row was deleted, its view changed):
  // an anchor that is not in the page has no place to hang from.
  useEffect(() => {
    const anchor = anchorRef.current;
    if (anchor && !anchor.isConnected) closing.current("outside");
  });

  // Placed before paint, so the panel never shows at its starting place. The style is written
  // to the element, not kept in state: a re-place (scroll, resize, the list getting shorter)
  // then costs no render, and React's own `style` prop never fights it.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const body = panel.querySelector<HTMLElement>(".ui-popover-body");
    const place = () => {
      const anchor = anchorRef.current;
      if (anchor && !anchor.isConnected) return;
      // The height the panel would have uncapped: what it shows now plus what its body hides.
      // Not measured by lifting the cap: that makes the body's scroll position jump to the top.
      const natural = panel.offsetHeight + (body ? body.scrollHeight - body.clientHeight : 0);
      const spot = placePopover({
        anchor: viewportRect(anchor),
        panel: { width: Math.min(width, window.innerWidth), height: natural },
        viewport: { width: window.innerWidth, height: window.innerHeight },
        placement,
        align,
      });
      panel.style.top = `${spot.top}px`;
      panel.style.left = `${spot.left}px`;
      panel.style.width = `${spot.width}px`;
      panel.style.maxHeight = `${spot.maxHeight}px`;
      panel.dataset.placement = spot.placement;
    };
    // A scroll inside the panel (a long body) moves nothing: re-placing would be work on every frame.
    const onScroll = (event: Event) => {
      if (event.target instanceof Node && panel.contains(event.target)) return;
      place();
    };
    place();
    window.addEventListener("resize", place);
    // Capture: a scroll in any ancestor moves the anchor, not only the window's.
    window.addEventListener("scroll", onScroll, true);
    // The list of a Select shrinks while its search narrows it: re-place so a panel flipped above stays attached.
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    observer?.observe(panel);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", onScroll, true);
      observer?.disconnect();
    };
  }, [anchorRef, width, placement, align]);

  // An element the browser lands on after Tab is behind the panel in the DOM order (it is in the
  // overlay root), so a Tab off its end closes it and continues from the trigger.
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // Not a Tab in a child overlay: that one has its own handling.
    if (event.key !== "Tab" || !panelRef.current || !panelRef.current.contains(event.target as Node)) return;
    const items = tabbables(panelRef.current);
    const edge = event.shiftKey ? items[0] : items[items.length - 1];
    // A menu's items are not tab stops (no `edge`): Tab from any of them leaves it.
    if (items.length > 0 && document.activeElement !== edge && document.activeElement !== panelRef.current) return;
    if (event.shiftKey) event.preventDefault();
    onClose("action");
  }

  function onBlur(event: FocusEvent<HTMLDivElement>) {
    // A child overlay (a Select, a Menu) is drawn elsewhere but its events reach here through the
    // React tree: its focus changes are not this panel's.
    if (!panelRef.current?.contains(event.target)) return;
    const next = event.relatedTarget;
    // `null` is the focus going to the page's body or the browser's own chrome: a click on text
    // inside the panel does that, so it is not "leaving".
    if (!(next instanceof Node)) return;
    if (insideOrAnchor(next)) return;
    onClose("blur");
  }

  // Only where it starts; `place` above moves it.
  const start: CSSProperties = { top: 0, left: 0, width };

  return (
    <Portal>
      <Scope value={register}>
        <div
          ref={panelRef}
          id={id}
          className={cx("ui-popover", className)}
          data-placement={placement}
          data-bare={role === "none" || undefined}
          role={role === "dialog" ? "dialog" : undefined}
          aria-label={role === "dialog" && !title ? label : undefined}
          aria-labelledby={role === "dialog" && title ? titleId : undefined}
          tabIndex={-1}
          style={start}
          onKeyDown={onKeyDown}
          onBlur={onBlur}
        >
          {(title || hint) && (
            <header className="ui-popover-head">
              <span id={titleId} className="ui-popover-title">
                {title}
              </span>
              {hint && <span className="ui-popover-hint">{hint}</span>}
            </header>
          )}
          <div className="ui-popover-body" data-overlay-body>
            {children}
          </div>
          {footer && <footer className="ui-popover-footer">{footer}</footer>}
        </div>
      </Scope>
    </Portal>
  );
}

type PopoverProps = Omit<PanelContent, "children"> & {
  /** Draws the button that opens the popover; spread `props` on it (it carries `aria-expanded` and `aria-controls`). */
  trigger: (props: OverlayTriggerProps) => ReactNode;
  /** The content, or a function of `close` for a body whose own button (Move, Cancel) ends it. */
  children: ReactNode | ((api: { close: () => void }) => ReactNode);
  /** Controlled use; leave both out and the popover keeps its own state. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  placement?: Placement;
  align?: Align;
  width?: number;
};

/**
 * A small panel anchored to the button that opened it (Move to…, a filter, a model choice):
 * an optional title, the body, an optional footer with the action. No scrim; Esc, a click
 * outside or the focus leaving closes it, and Esc or the body's own action returns the focus
 * to the button. On a phone the same content goes in a BottomSheet: use `ResponsiveOverlay`
 * unless the popover is wanted on every screen size.
 */
export function Popover({
  trigger,
  children,
  open,
  onOpenChange,
  placement,
  align,
  width,
  ...content
}: PopoverProps) {
  const overlay = useOverlayTrigger({ open, onOpenChange, haspopup: "dialog" });
  const { close } = overlay;
  return (
    <>
      {trigger(overlay.triggerProps)}
      {overlay.open && (
        <PopoverSurface
          {...content}
          anchorRef={overlay.anchorRef}
          id={overlay.panelId}
          onClose={close}
          placement={placement}
          align={align}
          width={width}
        >
          {typeof children === "function" ? children({ close: () => close("action") }) : children}
        </PopoverSurface>
      )}
    </>
  );
}
