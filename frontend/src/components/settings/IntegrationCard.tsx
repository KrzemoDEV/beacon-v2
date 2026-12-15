import { useId, type ReactNode } from "react";
import { PageError } from "../shell";
import { Skeleton, StatusPill } from "../ui";

type CardProps = {
  /** The lamp bar on the left: done = working, error = failing, waiting = degraded, idle = off or not set up. */
  tone: "done" | "error" | "waiting" | "idle";
  title: string;
  caption: string;
  icon: ReactNode;
  /** The state as a `StatusPill` (a lamp and a word). */
  status?: ReactNode;
};

/**
 * One integration on Settings (knowledge base, AI endpoint, LLM tracing): an icon, the name as a
 * heading, a caption, the state as a pill, then the body (facts, a callout when it fails) and
 * the actions. A region named after its heading.
 */
export function IntegrationCard({
  tone,
  title,
  caption,
  icon,
  status,
  actions,
  children,
}: CardProps & { actions?: ReactNode; children?: ReactNode }) {
  const titleId = useId();
  return (
    <section className="settings-card" data-tone={tone} aria-labelledby={titleId}>
      <header className="settings-card-head">
        <span className="settings-card-icon" aria-hidden="true">
          {icon}
        </span>
        <div className="settings-card-title">
          <h2 id={titleId}>{title}</h2>
          <span className="settings-card-caption">{caption}</span>
        </div>
        {status && <span className="settings-card-status">{status}</span>}
      </header>
      {children && <div className="settings-card-body">{children}</div>}
      {actions && <footer className="settings-card-actions">{actions}</footer>}
    </section>
  );
}

/**
 * The card of a status that has not arrived: a skeleton while it loads, a red `PageError` with Retry
 * when it could not be read. The other cards of the page are not held back. `what` completes the
 * sentences: "the knowledge base status".
 *
 * A function that returns an `IntegrationCard`, not a component: the card stays the same element
 * when the status arrives, so it is not rebuilt (and nothing that holds it goes stale).
 */
export function unreadIntegrationCard({
  what,
  failed,
  error,
  onRetry,
  ...card
}: Omit<CardProps, "tone" | "status"> & {
  what: string;
  failed: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  return failed ? (
    <IntegrationCard {...card} tone="error" status={<StatusPill tone="error" label="not read" />}>
      <PageError title={`Could not read ${what}`} error={error} onRetry={onRetry} />
    </IntegrationCard>
  ) : (
    <IntegrationCard {...card} tone="idle">
      <Skeleton kind="row" count={2} label={`Loading ${what}`} />
    </IntegrationCard>
  );
}
