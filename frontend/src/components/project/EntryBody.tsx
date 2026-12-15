import { useId, useMemo, useRef, useState } from "react";
import { parseMarkdown } from "../../eventText";
import { Markdown } from "../Markdown";
import { Button } from "../ui";
import { useIsMobile } from "../../useIsMobile";
import { useOverflows } from "./useOverflow";

/** A text longer than this is offered "Show details" even where the measure cannot tell (it never is cut short for it). */
const LONG_CHARS = 240;

/**
 * The text of an entry in the sunken box under its summary: through the panel's own Markdown reader
 * (text, bold and code only, never markup or links), cut to two lines until "Show details".
 */
export function EntryBody({ text }: { text: string }) {
  const id = useId();
  const phone = useIsMobile();
  const [open, setOpen] = useState(false);
  const cut = useRef<HTMLDivElement>(null);
  const blocks = useMemo(() => parseMarkdown(text, { headings: true }), [text]);
  // Collapsed, only the first block shows, cut to two lines: it overflows, or there are more blocks.
  const overflows = useOverflows(cut, !open, (root) => root.querySelector<HTMLElement>(".md > :first-child"));
  const expandable = overflows || blocks.length > 1 || text.length > LONG_CHARS;

  return (
    <div className="proj-le-body">
      <div id={id} ref={cut} className="proj-le-cut" data-open={open || undefined}>
        <Markdown blocks={blocks} />
      </div>
      {expandable && (
        <Button
          variant="link"
          size={phone ? "lg" : "sm"}
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          {open ? "Hide details" : "Show details"}
        </Button>
      )}
    </div>
  );
}
