import { useRef } from "react";
import { useIsMobile } from "../../useIsMobile";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";
import { XIcon } from "../icons";
import { Button } from "../ui";

/**
 * "Machine · studio" with a way to remove it: the board shows what it is filtered to, so a list
 * that is shorter than the fleet is never a mystery. The name is the address's text: shown as text.
 * Removing the filter removes the chip, so the focus goes back to the board (`data-focus-home`).
 */
export function MachineFilterChip({ machine, onRemove }: { machine: string; onRemove: () => void }) {
  const mobile = useIsMobile();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <div className="sess-filter">
      <span className="sess-filter-lead">Showing only</span>
      <Button ref={button} variant="secondary" size={mobile ? "lg" : "sm"} icon={<XIcon />} aria-label={`Machine · ${machine}, remove the filter`} onClick={onRemove}>
        Machine · {machine}
      </Button>
    </div>
  );
}
