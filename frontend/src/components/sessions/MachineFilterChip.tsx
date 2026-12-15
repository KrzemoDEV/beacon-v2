import { useIsMobile } from "../../useIsMobile";
import { XIcon } from "../icons";
import { Button } from "../ui";

/**
 * "Machine · studio" with a way to remove it: the board shows what it is filtered to, so a list
 * that is shorter than the fleet is never a mystery. The name is the address's text: shown as text.
 */
export function MachineFilterChip({ machine, onRemove }: { machine: string; onRemove: () => void }) {
  const mobile = useIsMobile();
  return (
    <div className="sess-filter">
      <span className="sess-filter-lead">Showing only</span>
      <Button variant="secondary" size={mobile ? "lg" : "sm"} icon={<XIcon />} aria-label={`Machine · ${machine}, remove the filter`} onClick={onRemove}>
        Machine · {machine}
      </Button>
    </div>
  );
}
