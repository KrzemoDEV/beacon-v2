/** What `getBoundingClientRect()` returns, as plain numbers: the function below is tested with these. */
export type Rect = { top: number; left: number; right: number; bottom: number };
export type Size = { width: number; height: number };

export type Placement = "below" | "above";
export type Align = "start" | "end";

export type PopoverPosition = {
  /** Viewport coordinates of the panel's top left corner (the panel is `position: fixed`). */
  top: number;
  left: number;
  /** The side it ended up on: the preferred one, unless it does not fit there. */
  placement: Placement;
  /** The room on that side: a taller panel scrolls its body instead of leaving the screen. */
  maxHeight: number;
  /** The panel's width, never wider than the viewport. */
  width: number;
};

/**
 * Where a popover goes. It sits on the preferred side of its anchor; when it does not fit
 * there it goes to the other side if it fits on that one, else to whichever side has more
 * room and gets a `maxHeight` so it scrolls. It lines up with the anchor's left (`start`) or
 * right (`end`) edge and is then moved back inside the viewport. Pure, so the flip is testable
 * without a layout engine.
 */
export function placePopover({
  anchor,
  panel,
  viewport,
  placement = "below",
  align = "start",
  gap = 8,
  margin = 8,
}: {
  anchor: Rect;
  panel: Size;
  viewport: Size;
  placement?: Placement;
  align?: Align;
  gap?: number;
  margin?: number;
}): PopoverPosition {
  const room = {
    below: viewport.height - anchor.bottom - gap - margin,
    above: anchor.top - gap - margin,
  };
  const other: Placement = placement === "below" ? "above" : "below";
  let side = placement;
  if (panel.height > room[placement] && (panel.height <= room[other] || room[other] > room[placement])) {
    side = other;
  }

  const maxHeight = Math.max(0, room[side]);
  const height = Math.min(panel.height, maxHeight);
  const top = side === "below" ? anchor.bottom + gap : anchor.top - gap - height;

  const width = Math.min(panel.width, viewport.width - 2 * margin);
  const wanted = align === "start" ? anchor.left : anchor.right - width;
  const left = Math.max(margin, Math.min(wanted, viewport.width - width - margin));

  return {
    top: Math.max(margin, Math.min(top, viewport.height - height - margin)),
    left,
    placement: side,
    maxHeight,
    width,
  };
}
