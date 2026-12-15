import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { parseMarkdown } from "../../eventText";
import { Markdown } from "../Markdown";
import { Button } from "../ui";

/**
 * The proposal's reasons, from an agent: rendered by `Markdown` only. On a phone it is cut to three
 * lines with "Show the whole proposal", and only a text that really is longer gets the button.
 */
export function Why({ text, phone }: { text: string; phone: boolean }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  const [open, setOpen] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const body = useRef<HTMLDivElement>(null);
  const bodyId = useId();

  // Measured while cut: the text is longer than its three lines. Once opened, the answer stays.
  useLayoutEffect(() => {
    const element = body.current;
    if (!element || !phone || open) return;
    const measure = () => setOverflows(element.scrollHeight > element.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [phone, open, text]);

  const cut = phone && !open;
  return (
    <div className="rq-why">
      <p className="rq-kicker">Why</p>
      <div ref={body} id={bodyId} className="rq-why-body" data-cut={cut || undefined} data-fade={(cut && overflows) || undefined}>
        <Markdown blocks={blocks} />
      </div>
      {phone && (open || overflows) && (
        <Button variant="link" size="lg" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show the whole proposal"}
        </Button>
      )}
    </div>
  );
}
