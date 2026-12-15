import { useEffect, useState } from "react";
import { MenuItem, useMenuClose } from "../ui";

/** How long "Copied" stays in the menu before it closes. */
const COPIED_MS = 800;

/**
 * "Copy ID" / "Copy slug" in a ⋯ menu. The item stays open to say "Copied", then the menu closes
 * and the focus returns to its button. A blocked clipboard (outside https or localhost, or refused)
 * shows the value to copy by hand.
 */
export function CopyMenuItem({ label, value }: { label: string; value: string }) {
  const closeMenu = useMenuClose();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  useEffect(() => {
    if (state !== "copied") return;
    const timer = window.setTimeout(closeMenu, COPIED_MS);
    return () => window.clearTimeout(timer);
  }, [state, closeMenu]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <>
      <MenuItem keepOpen label={state === "copied" ? "Copied" : label} onSelect={() => void copy()} />
      {state === "failed" && (
        <p role="alert" className="proj-menu-note">
          The browser blocked the clipboard. Copy it by hand: <code>{value}</code>
        </p>
      )}
    </>
  );
}
