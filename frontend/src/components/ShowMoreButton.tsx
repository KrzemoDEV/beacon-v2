import { useIsMobile } from "../useIsMobile";
// From its file, not the index: the index reaches MarkdownEditor, which reaches Markdown, which reaches
// this (a cycle the build cannot split into chunks).
import { Button } from "./ui/Button";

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
  // A text link, and the 44 px target on a phone.
  const size = useIsMobile() ? "lg" : "sm";
  return (
    <Button variant="link" size={size} aria-expanded={open} aria-controls={controls} onClick={onToggle}>
      {open ? openLabel : label}
    </Button>
  );
}
