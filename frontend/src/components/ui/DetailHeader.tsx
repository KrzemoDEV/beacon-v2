import type { ReactNode } from "react";
import { useIsMobile } from "../../useIsMobile";
import { cx, type StatusTone } from "./tones";

/**
 * The head card of one session, task or project: the status (and flags such as "needs
 * you"), the title with an optional subtitle, a meta line of `MetaItem`s and the actions.
 * `tone` is the status: it colours the lamp bar on the left; the status word itself goes
 * in the `status` slot (a `StatusPill`), so the colour is never alone. The title is the
 * page's heading (`level`, `h1` by default).
 *
 * `actions` sit at the right of the card; on a phone they are at its top right, beside the title.
 * With `actionsBelow` a phone gets them as a full-width row under the card instead (a primary
 * action edge to edge, the ⋯ menu beside it): pass the buttons with `block` and `size="lg"`.
 */
export function DetailHeader({
  tone,
  title,
  subtitle,
  status,
  flags,
  meta,
  actions,
  actionsBelow = false,
  level = 1,
}: {
  tone: StatusTone;
  title: string;
  subtitle?: string;
  status?: ReactNode;
  flags?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  actionsBelow?: boolean;
  /**
   * The title's heading level: 1 when this is the page's own heading. The panel's shell must then
   * not draw an `h1` of its own on that page (two `h1`s are two page titles).
   */
  level?: 1 | 2;
}) {
  const Heading = `h${level}` as "h1" | "h2";
  const phone = useIsMobile();
  const below = actionsBelow && phone;
  const header = (
    <header className={cx("ui-detail-header", "ui-hue")} data-tone={tone}>
      <div className="ui-detail-header-main">
        {(status || flags) && (
          <div className="ui-detail-header-top">
            {status}
            {flags}
          </div>
        )}
        <Heading className="ui-detail-header-title">
          <span>{title}</span>
          {subtitle && (
            <>
              {/* Spaces between the spans: the accessible name reads "studio billing-api". */}{" "}
              <span className="ui-detail-header-separator" aria-hidden="true">
                /
              </span>{" "}
              <span className="ui-detail-header-subtitle">{subtitle}</span>
            </>
          )}
        </Heading>
        {meta && <div className="ui-detail-header-meta">{meta}</div>}
      </div>
      {actions && !below && <div className="ui-detail-header-actions">{actions}</div>}
    </header>
  );
  if (!below || !actions) return header;
  return (
    <>
      {header}
      <div className="ui-detail-actions-below">{actions}</div>
    </>
  );
}

/** One fact of a header's meta line: an icon and a short value (tool, branch, age, ID); `mono` for IDs and ages. */
export function MetaItem({ icon, mono = false, children }: { icon?: ReactNode; mono?: boolean; children: ReactNode }) {
  return (
    <span className="ui-meta-item" data-mono={mono || undefined}>
      {icon && (
        <span className="ui-meta-item-icon" aria-hidden="true">
          {icon}
        </span>
      )}
      <span className="ui-meta-item-value">{children}</span>
    </span>
  );
}
