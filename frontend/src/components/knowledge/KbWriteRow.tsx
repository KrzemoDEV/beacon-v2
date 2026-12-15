import type { ReactNode, Ref } from "react";
import type { KbWrite } from "../../api/kb";
import { Lamp } from "../ui";
import { writeKind, writeLamp, writeSentence } from "./kbWrites";

/**
 * A page Beacon writes into the KB (the digest, a daily note): the state as a lamp and its word,
 * what the page is, its path, what happened to it, and the fix in `actions`. The row is a focus
 * target (`tabIndex -1`): when an action changes the state, the button that was pressed is gone
 * and the focus goes here. No action is yellow: nothing here is "the" action of the page.
 */
export function KbWriteRow({
  write,
  actions,
  error,
  stack = false,
  ref,
  now,
}: {
  write: KbWrite;
  actions?: ReactNode;
  /** What the last action on this page answered, when it was refused. */
  error?: string | null;
  stack?: boolean;
  ref?: Ref<HTMLLIElement>;
  now?: number;
}) {
  const lamp = writeLamp(write.state);
  return (
    <li
      ref={ref}
      className="pk-write"
      data-layout={stack ? "stack" : "row"}
      tabIndex={-1}
      aria-label={`${write.path}, ${lamp.word}`}
      data-write={write.id}
    >
      <div className="pk-write-main">
        <div className="pk-write-head">
          <span className="pk-state pk-hue" data-tone={lamp.tone}>
            <Lamp tone={lamp.tone} halo />
            {lamp.word}
          </span>
          <span className="pk-kicker">{writeKind(write)}</span>
        </div>
        <code className="pk-path">{write.path}</code>
        <p className="pk-note">{writeSentence(write, now)}</p>
        {error && (
          <p role="alert" className="pk-error">
            {error}
          </p>
        )}
      </div>
      {actions && <div className="pk-write-actions">{actions}</div>}
    </li>
  );
}
