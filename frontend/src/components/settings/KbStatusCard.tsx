import type { UseQueryResult } from "@tanstack/react-query";
import type { KbStatus } from "../../api/kb";
import { webHref } from "../../llmFormat";
import { ago } from "../../sessions";
import { AlertIcon } from "../icons";
import { Callout, FactList, FactRow, LinkButton, StatusPill } from "../ui";
import { IntegrationCard, unreadIntegrationCard } from "./IntegrationCard";
import { BookIcon, ExternalIcon } from "./icons";
import { useAppeared } from "./useAppeared";

/** The link is on and its last poll failed. */
export function kbFailing(status: KbStatus | undefined): boolean | undefined {
  return status && status.enabled && status.last_error !== null;
}

/** "kb.example" of "https://kb.example/wiki", or null for an address that does not parse. */
function hostOf(url: string): string | null {
  try {
    return new URL(url).host;
  } catch {
    return null;
  }
}

/**
 * Settings -> Integrations: the knowledge-base link. In sync, poll failing (red callout: what
 * failed, when, what still works) or off (which variables turn it on).
 */
export function KbStatusCard({ query, phone }: { query: UseQueryResult<KbStatus>; phone: boolean }) {
  const status = query.data;
  const failing = kbFailing(status);
  const announce = useAppeared(failing);
  const card = { title: "Knowledge base", icon: <BookIcon /> };

  if (!status) {
    return unreadIntegrationCard({
      ...card,
      caption: "Shared pages agents can read",
      what: "the knowledge base status",
      failed: query.isError,
      error: query.error,
      onRetry: () => void query.refetch(),
    });
  }
  if (!status.enabled) {
    return (
      <IntegrationCard {...card} tone="idle" caption="Not linked" status={<StatusPill tone="idle" label="off" />}>
        <p className="settings-idle">
          The knowledge-base link is off. Set <code>BEACON_KB_URL</code> in Beacon's environment (and{" "}
          <code>BEACON_KB_WRITE_URL</code> to allow writes) and restart; see the README.
        </p>
      </IntegrationCard>
    );
  }

  // The address is the operator's setting, but only http(s) may become a link.
  const browseHref = webHref(status.browse_url);
  const host = browseHref ? hostOf(browseHref) : null;
  const caption = [status.adapter, host].filter(Boolean).join(" · ") || "Shared pages agents can read";
  const polled = status.last_poll_at !== null;
  const pill = failing ? (
    <StatusPill tone="error" label="poll failing" />
  ) : polled ? (
    <StatusPill tone="done" label="in sync" />
  ) : (
    <StatusPill tone="idle" label="not polled yet" />
  );
  const total = status.pages_total;
  const share = total > 0 ? Math.min(100, (status.pages_indexed / total) * 100) : 0;

  return (
    <IntegrationCard
      {...card}
      tone={failing ? "error" : polled ? "done" : "idle"}
      caption={caption}
      status={pill}
      actions={
        browseHref && (
          <LinkButton href={browseHref} variant="ghost" size={phone ? "lg" : "sm"} icon={<ExternalIcon />}>
            Open KB
          </LinkButton>
        )
      }
    >
      {failing && (
        <Callout
          tone="error"
          icon={<AlertIcon />}
          alert={announce}
          title={status.last_poll_at ? `Last poll failed ${ago(status.last_poll_at)} ago` : "Last poll failed"}
          extra={
            status.last_ok_at
              ? `Agents still search the ${status.pages_indexed} pages read at the last good poll, ${ago(status.last_ok_at)} ago. Beacon retries on its next poll.`
              : "No poll has worked yet, so no page has been read. Beacon retries on its next poll."
          }
        >
          {status.last_error}
        </Callout>
      )}
      <FactList className="settings-facts" labelWidth={96}>
        <FactRow label="Writes" value={status.writes_enabled ? "on" : "off (read-only)"} />
        <FactRow
                    label="Search"
          value={status.search_enabled ? "kb_search offered to agents" : "off"}
        />
        {failing ? (
          <FactRow
                        mono
            label="Last good poll"
            value={status.last_ok_at ? `${ago(status.last_ok_at)} ago` : "never"}
          />
        ) : (
          <FactRow
                        mono
            label="Last poll"
            value={status.last_poll_at ? `${ago(status.last_poll_at)} ago · ok` : "not yet"}
          />
        )}
      </FactList>
      <div className="settings-meter-block">
        <p className="settings-kicker">Pages read</p>
        <div
          role="img"
          aria-label={`Pages read: ${status.pages_indexed} of ${total} listed`}
          className="settings-meter"
        >
          <span style={{ width: `${share}%` }} />
        </div>
        <p className="settings-meter-text">
          {status.pages_indexed} of {total} listed
        </p>
      </div>
    </IntegrationCard>
  );
}
