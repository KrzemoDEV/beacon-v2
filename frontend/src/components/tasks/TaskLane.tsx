import { useId, type ReactNode, type Ref } from "react";
import type { StatusTone } from "../ui";
import { Lamp, formatCount } from "../ui";

/**
 * One lane of the board: a header (a lamp and the name in the lane's hue, what it means, how many
 * there are in all) over a quiet track that holds the cards. `count` is the server's true total,
 * which may be more than the cards loaded. The lane is a place the focus can return to when the
 * button that had it leaves with its card.
 */
export function TaskLane({
  title,
  subtitle,
  tone,
  count,
  empty,
  isEmpty,
  children,
  footer,
  ref,
}: {
  title: string;
  subtitle: string;
  tone: StatusTone;
  count: number;
  empty: string;
  /** No card is on view (the lane may still have tasks the list did not load). */
  isEmpty: boolean;
  children: ReactNode;
  footer?: ReactNode;
  ref?: Ref<HTMLElement>;
}) {
  const headingId = useId();
  return (
    <section ref={ref} className="tk-lane" data-tone={tone} aria-labelledby={headingId} data-focus-home tabIndex={-1}>
      <header className="tk-lane-head">
        <div className="tk-lane-text">
          <h2 id={headingId} className="tk-lane-name">
            <Lamp tone={tone} halo />
            {title}
          </h2>
          <p className="tk-lane-sub">{subtitle}</p>
        </div>
        <span className="tk-lane-count">
          {formatCount(count)}
          <span className="visually-hidden"> {count === 1 ? "task" : "tasks"}</span>
        </span>
      </header>
      <div className="tk-lane-body">
        {isEmpty ? <p className="tk-lane-empty">{empty}</p> : children}
        {footer}
      </div>
    </section>
  );
}
