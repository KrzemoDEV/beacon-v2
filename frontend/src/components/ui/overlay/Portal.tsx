import type { ReactNode } from "react";
import { createPortal } from "react-dom";

const ROOT_ID = "overlay-root";

/**
 * The one element every overlay (popover, sheet, modal) is drawn into: a child of `<body>`, so
 * no ancestor's `overflow`, `transform` or stacking context can clip or reorder it. It is
 * created on first use; there is exactly one.
 */
function overlayRoot(): HTMLElement {
  const existing = document.getElementById(ROOT_ID);
  if (existing) return existing;
  const root = document.createElement("div");
  root.id = ROOT_ID;
  document.body.appendChild(root);
  return root;
}

/** Draws `children` in the overlay root. React events still bubble to the component's parent. */
export function Portal({ children }: { children: ReactNode }) {
  return createPortal(children, overlayRoot());
}
