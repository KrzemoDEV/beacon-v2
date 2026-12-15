import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { SignalBadge } from "./SignalBadge";

/**
 * "Live updates lost": shown above the page while the stream reconnects (guide: States, Error). No
 * modal: the header badge says Reconnecting, and this says since when and that the data on screen
 * may be old. `since` is a `Date.now()` value.
 *
 * Mount it inside a live region (`role="status"`) that is already on the page: a region inserted
 * together with its text is not announced reliably. The layout's `.app-live` is that region.
 */
export function ReconnectingNotice({ since }: { since: number }) {
  const now = useNow();
  return (
    <div className="app-notice">
      <SignalBadge tone="reconnecting">Reconnecting</SignalBadge>
      <p>
        What you see may be old: live updates are paused.{" "}
        {/* The age changes every second: inside the live region it must not be read out each time. */}
        <span className="app-notice-age" aria-hidden="true">
          Paused {ago(new Date(since).toISOString(), now)} ago.
        </span>
      </p>
    </div>
  );
}
