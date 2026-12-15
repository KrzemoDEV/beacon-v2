import { useIsMobile } from "../useIsMobile";
import { Button } from "./ui";

/** The "Show more" / "Show less" toggle under a clamped text; `controls` is the id of the text it opens. */
export function ShowMoreButton({
  open,
  controls,
  onToggle,
  label,
  openLabel,
}: {
  open: boolean;
  controls: string;
  onToggle: () => void;
  label: string;
  openLabel: string;
}) {
  // A quiet button, and the 44 px target on a phone.
  const size = useIsMobile() ? "lg" : "sm";
  return (
    <Button variant="ghost" size={size} aria-expanded={open} aria-controls={controls} onClick={onToggle}>
      {open ? openLabel : label}
    </Button>
  );
}
