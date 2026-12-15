import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Connection } from "./usePanelStream";

/**
 * A small rounded badge in the page header. `live` is the connection (green lamp), `reconnecting`
 * is amber, `connecting` is grey while the stream opens, and `accent` is "N need you" in the signal
 * colour. The lamp is decoration; the words say what it is. With `to` it is a link.
 */
export function SignalBadge({
  tone,
  to,
  children,
}: {
  tone: "live" | "reconnecting" | "connecting" | "accent";
  to?: string;
  children: ReactNode;
}) {
  const content = (
    <>
      <span className="app-signal-lamp" aria-hidden="true" />
      {children}
    </>
  );
  return to ? (
    <Link to={to} className="app-signal" data-tone={tone}>
      {content}
    </Link>
  ) : (
    <span className="app-signal" data-tone={tone}>
      {content}
    </span>
  );
}

const CONNECTION_LABEL: Record<Connection, string> = {
  live: "Live",
  connecting: "Connecting",
  reconnecting: "Reconnecting",
};

/** The state of the live stream as a badge: Live, Connecting or Reconnecting. */
export function ConnectionBadge({ connection }: { connection: Connection }) {
  return <SignalBadge tone={connection}>{CONNECTION_LABEL[connection]}</SignalBadge>;
}
