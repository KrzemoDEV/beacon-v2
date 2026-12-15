import type { FormEventHandler, ReactNode } from "react";
import { BeaconMark } from "../icons";

type Props = {
  title: string;
  /** The sentence under the title: what this screen is and what to do. */
  body?: ReactNode;
  /** A pill at the right of the brand (locked, unreachable). */
  status?: ReactNode;
  /** The card's content: a field, the values to copy, an error line. */
  children?: ReactNode;
  /** The actions: the one primary button, and anything quieter under it. */
  actions?: ReactNode;
  /** A quiet foot under a hairline: where to go when this does not work. */
  foot?: ReactNode;
  /** `role="alert"` for the body when it announces something that went wrong. */
  bodyRole?: "alert";
  /** The two screens with values to copy are wider than the login. */
  wide?: boolean;
} & ({ as?: "section" } | { as: "form"; onSubmit: FormEventHandler<HTMLFormElement>; busy?: boolean });

/**
 * The one card on a screen outside the panel's shell: login, the panel is not configured, the
 * backend is unreachable. The Beacon mark and name, the screen's `h1`, a sentence, then the body,
 * the actions (one primary) and a quiet foot. A phone gets the full width with 16 px gutters
 * (styles/shell.css). As a `form` it is the login form: the title names it.
 */
export function GateCard({ title, body, status, children, actions, foot, bodyRole, wide, ...rest }: Props) {
  const content = (
    <>
      <header className="gate-brand">
        <span className="gate-mark">
          <BeaconMark />
        </span>
        <p className="gate-name">
          <b>Beacon</b>
          <small>Control room</small>
        </p>
        {status && <span className="gate-status">{status}</span>}
      </header>
      <div className="gate-text">
        <h1 className="gate-title">{title}</h1>
        {body && (
          <p className="gate-body" role={bodyRole}>
            {body}
          </p>
        )}
      </div>
      {children && <div className="gate-main">{children}</div>}
      {actions && <div className="gate-actions">{actions}</div>}
      {foot && <footer className="gate-foot">{foot}</footer>}
    </>
  );
  if (rest.as === "form") {
    return (
      <form className="gate-card" data-wide={wide || undefined} onSubmit={rest.onSubmit} aria-busy={rest.busy || undefined} noValidate>
        {content}
      </form>
    );
  }
  return (
    <section className="gate-card" data-wide={wide || undefined}>
      {content}
    </section>
  );
}
