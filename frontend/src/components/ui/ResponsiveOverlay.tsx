import type { ReactNode } from "react";
import { useIsMobile } from "../../useIsMobile";
import { BottomSheet } from "./BottomSheet";
import { PopoverSurface } from "./Popover";
import type { Align, Placement } from "./overlay/position";
import { useOverlayTrigger, type OverlayTriggerProps, type Popup } from "./overlay/useOverlayTrigger";

export type ResponsiveOverlayApi = {
  /** Ends the overlay and returns the focus to the trigger: the body's own action (Move, Cancel, a chosen row) calls it. */
  close: () => void;
  /** The id the content must carry when it is the popup (`haspopup` is `menu` or `listbox`): the trigger's `aria-controls` points at it. */
  panelId: string;
  /** True when the overlay is a sheet: rows can be taller. */
  sheet: boolean;
};

type Props = {
  trigger: (props: OverlayTriggerProps) => ReactNode;
  /** The overlay's heading: a Popover's title, a sheet's title (a sheet always has one). */
  title: string;
  /** Muted words at the end of a Popover's heading line. Not shown in a sheet. */
  hint?: string;
  /** The footer's buttons. Given as a function it receives the same api as `children`: its `close` ends the overlay (and returns the focus), so no open state needs to be kept just for it. */
  footer?: ReactNode | ((api: ResponsiveOverlayApi) => ReactNode);
  children: (api: ResponsiveOverlayApi) => ReactNode;
  /**
   * What the trigger opens. `dialog` (default): the overlay is a dialog named by `title`.
   * `menu` / `listbox`: the content is the popup and carries `panelId` and its own role and name;
   * the Popover has no heading line (a menu has none), the sheet keeps its title.
   */
  haspopup?: Popup;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  placement?: Placement;
  align?: Align;
  width?: number;
  /** Menu and Select also open with the Down arrow. */
  openOnArrowDown?: boolean;
};

/**
 * The standing rule for a small choice: a Popover under its button on a desktop, a BottomSheet
 * on a phone, from the same children (`useIsMobile`, so it follows a rotation). Menu and Select
 * are built on it; use it directly for "Move to…" and the other choices that are neither.
 */
export function ResponsiveOverlay({
  trigger,
  title,
  hint,
  footer,
  children,
  haspopup = "dialog",
  open,
  onOpenChange,
  placement,
  align,
  width,
  openOnArrowDown,
}: Props) {
  const mobile = useIsMobile();
  const overlay = useOverlayTrigger({ open, onOpenChange, haspopup, openOnArrowDown });
  const { close } = overlay;
  const dialog = haspopup === "dialog";
  const api: ResponsiveOverlayApi = { close: () => close("action"), panelId: overlay.panelId, sheet: mobile };
  const body = children(api);
  const foot = typeof footer === "function" ? footer(api) : footer;

  return (
    <>
      {trigger(overlay.triggerProps)}
      {overlay.open &&
        (mobile ? (
          <BottomSheet
            open
            onClose={() => close("action")}
            title={title}
            footer={foot}
            id={dialog ? overlay.panelId : undefined}
          >
            {body}
          </BottomSheet>
        ) : (
          <PopoverSurface
            anchorRef={overlay.anchorRef}
            onClose={close}
            id={dialog ? overlay.panelId : undefined}
            role={dialog ? "dialog" : "none"}
            title={dialog ? title : undefined}
            hint={dialog ? hint : undefined}
            footer={foot}
            placement={placement}
            align={align}
            width={width}
          >
            {body}
          </PopoverSurface>
        ))}
    </>
  );
}
