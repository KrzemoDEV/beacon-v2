import { useEffect, useRef, useState } from "react";
import type { MachineSummary } from "../../api/client";
import { pageTarget, visibleRange } from "../../machines";
import { useIsMobile } from "../../useIsMobile";
import { ChevronLeftIcon, ChevronRightIcon, MonitorIcon } from "../icons";
import { Button, SectionCount, SectionHeader } from "../ui";
import { MachineCard } from "./MachineCard";

/** How long after the last scroll event the visible range is read (and announced). */
const SETTLE_MS = 120;

/** The distance from one card to the next (a card and its gap), measured from the layout. */
function cardStep(row: HTMLElement): number {
  const [first, second] = row.children;
  return first instanceof HTMLElement && second instanceof HTMLElement ? second.offsetLeft - first.offsetLeft : 0;
}

/**
 * The "Enrolled" section: a heading with a count, and the machine cards.
 *
 * Where the section is wide enough for three cards (CSS container query, `machines.css`) the
 * cards are one row of exactly three, the rest by horizontal scroll that snaps per card, with
 * "1–3 of N" and Previous / Next in the heading. Narrower, the cards wrap and the pager is
 * hidden by the same query. The row is measured, not the query asked: it scrolls sideways exactly
 * when its content is wider than its box, which is what the caption and the pager report.
 */
export function MachineScroller({
  machines,
  staleAfter,
  now,
  onRevoked,
}: {
  machines: MachineSummary[];
  staleAfter: number;
  now: number;
  onRevoked: () => void;
}) {
  const phone = useIsMobile();
  const row = useRef<HTMLUListElement>(null);
  const [position, setPosition] = useState({ scrollLeft: 0, step: 0, scrolls: false });
  const total = machines.length;
  const range = visibleRange(position.scrollLeft, position.step, total);

  // Read the layout: where the row is scrolled and whether it scrolls at all. The scroll position
  // settles first (a smooth scroll fires many events); a resize of the window or of the section
  // (the container query flipping) is read at once. The range is computed during render.
  useEffect(() => {
    const element = row.current;
    if (!element) return;
    let timer: number | undefined;
    const measure = () =>
      setPosition({
        scrollLeft: element.scrollLeft,
        step: cardStep(element),
        scrolls: element.scrollWidth > element.clientWidth + 1,
      });
    const onScroll = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(measure, SETTLE_MS);
    };
    measure();
    element.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", measure);
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(element);
    return () => {
      window.clearTimeout(timer);
      element.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  }, [total]);

  function go(direction: "previous" | "next") {
    const element = row.current;
    // An end button is `aria-disabled`, not `disabled`: it keeps the focus the press gave it and
    // announces itself as unavailable, so pressing it again does nothing.
    if (!element || (direction === "next" ? !range.hasNext : !range.hasPrevious)) return;
    // `scroll-behavior: smooth` (machines.css, not with reduced motion) animates this.
    element.scrollTo({ left: pageTarget(range, direction, total) * position.step });
  }

  const pager = (
    <div className="mach-pager">
      {/* Polite: the new range is spoken once the row has settled on it. */}
      <span className="mach-count" role="status">
        {range.from}–{range.to} of {total}
      </span>
      <Button
        iconOnly
        variant="ghost"
        size="lg"
        aria-label="Previous machines"
        icon={<ChevronLeftIcon />}
        aria-disabled={!range.hasPrevious}
        onClick={() => go("previous")}
      />
      <Button
        iconOnly
        variant="ghost"
        size="lg"
        aria-label="Next machines"
        icon={<ChevronRightIcon />}
        aria-disabled={!range.hasNext}
        onClick={() => go("next")}
      />
    </div>
  );

  return (
    <div className="mach-enrolled">
      <div className="mach-head">
        <SectionHeader
          tone="machines"
          size={phone ? "sm" : "md"}
          title={phone ? "Enrolled" : `Enrolled · ${total}`}
          caption={
            position.scrolls && total > 3 ? "Reporting first · three at a time, scroll sideways for more" : "Reporting first"
          }
          icon={<MonitorIcon />}
          end={phone ? <SectionCount size="sm">{total}</SectionCount> : total > 3 ? pager : undefined}
        />
      </div>
      <ul ref={row} className="mach-row" aria-label="Enrolled machines">
        {machines.map((machine) => (
          <li key={machine.machine_id}>
            <MachineCard machine={machine} staleAfter={staleAfter} now={now} onRevoked={onRevoked} />
          </li>
        ))}
      </ul>
    </div>
  );
}
