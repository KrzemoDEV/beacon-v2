import type { ReactNode } from "react";
import { CheckIcon } from "../icons";

/**
 * One numbered step of a guided flow (Add machine): a number on a rail (a green check once done),
 * a title, a line of detail and a body. Put the steps in an `<ol>`: a screen reader then hears
 * "item 1 of 2", and the current one is marked `aria-current="step"`. `state` is todo (muted),
 * active (the one to do now) or done (the check, and "(done)" in the title for a screen reader).
 * The last step has no rail below its number (`last`). The title is an `h2` unless `level` says
 * otherwise.
 */
export function StepItem({
  state,
  number,
  title,
  detail,
  last = false,
  level = 2,
  children,
}: {
  state: "done" | "active" | "todo";
  number: number;
  title: string;
  detail?: ReactNode;
  last?: boolean;
  level?: 2 | 3 | 4;
  children?: ReactNode;
}) {
  const Heading = `h${level}` as "h2" | "h3" | "h4";
  return (
    <li className="ui-step" data-state={state} data-last={last || undefined} aria-current={state === "active" ? "step" : undefined}>
      <span className="ui-step-number" aria-hidden="true">
        {state === "done" ? <CheckIcon /> : number}
      </span>
      <div className="ui-step-body">
        <Heading className="ui-step-title">
          {title}
          {state === "done" && <span className="visually-hidden"> (done)</span>}
        </Heading>
        {detail && <p className="ui-step-detail">{detail}</p>}
        {children && <div className="ui-step-content">{children}</div>}
      </div>
    </li>
  );
}
