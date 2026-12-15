import type { UseQueryResult } from "@tanstack/react-query";
import type { LlmStatus } from "../../api/llm";
import { webHref } from "../../llmFormat";
import { useRetryLlmStatus } from "../../llm";
import { ago } from "../../sessions";
import { AlertIcon, ListIcon } from "../icons";
import { Callout, FactList, FactRow, LinkButton, StatusPill } from "../ui";
import { CheckAgain } from "./CheckAgain";
import { IntegrationCard, unreadIntegrationCard } from "./IntegrationCard";
import { BroadcastIcon, ExternalIcon } from "./icons";
import { useAppeared } from "./useAppeared";

/** Tracing is set up and Phoenix did not answer. */
export function llmFailing(status: LlmStatus | undefined): boolean | undefined {
  return status && status.configured && status.reachable === false;
}

/**
 * Settings -> Integrations: LLM tracing in Phoenix. Reachable, down (red callout with the
 * server's detail) or not configured (which variable sets it up). Links to the calls and, when
 * Beacon knows where Phoenix is shown, into Phoenix.
 */
export function LlmStatusCard({ query, phone }: { query: UseQueryResult<LlmStatus>; phone: boolean }) {
  const check = useRetryLlmStatus();
  const status = query.data;
  const failing = llmFailing(status);
  const announce = useAppeared(failing);
  const card = { title: "LLM tracing", caption: "Every model call as a span", icon: <BroadcastIcon /> };

  if (!status) {
    return unreadIntegrationCard({
      ...card,
      what: "the tracing status",
      failed: query.isError,
      error: query.error,
      onRetry: () => void query.refetch(),
    });
  }
  if (!status.configured) {
    return (
      <IntegrationCard {...card} tone="idle" status={<StatusPill tone="idle" label="not configured" />}>
        <p className="settings-idle">
          Model calls are not traced. Set <code>BEACON_PHOENIX_URL</code> in Beacon's environment and restart (and{" "}
          <code>BEACON_PHOENIX_BROWSE_URL</code> for the Open Phoenix link); see the README.
        </p>
      </IntegrationCard>
    );
  }

  const pill = failing ? (
    <StatusPill tone="error" label="down" />
  ) : status.reachable ? (
    <StatusPill tone="done" label="reachable" />
  ) : (
    <StatusPill tone="idle" label="not checked" />
  );
  const size = phone ? "lg" : "sm";
  // The address is the operator's setting, but only http(s) may become a link.
  const browseHref = webHref(status.browse_url);

  return (
    <IntegrationCard
      {...card}
      tone={failing ? "error" : status.reachable ? "done" : "idle"}
      status={pill}
      actions={
        <>
          <LinkButton to="/audit/llm" variant="ghost" size={size} icon={<ListIcon />}>
            LLM calls
          </LinkButton>
          {browseHref && (
            <LinkButton href={browseHref} variant="ghost" size={size} icon={<ExternalIcon />}>
              Open Phoenix
            </LinkButton>
          )}
          <CheckAgain
            onCheck={() => check.mutate()}
            pending={check.isPending}
            error={check.error}
            checkedAt={status.checked_at}
            phone={phone}
            subject="tracing"
          />
        </>
      }
    >
      {failing && (
        <Callout
          tone="error"
          icon={<AlertIcon />}
          alert={announce}
          title={status.checked_at ? `Last check failed ${ago(status.checked_at)} ago` : "Last check failed"}
          extra="Beacon itself keeps working; the LLM calls page has nothing to show until Phoenix answers."
        >
          {status.detail ?? "The tracing server did not answer."}
        </Callout>
      )}
      <FactList className="settings-facts" labelWidth={96}>
        <FactRow label="Tracing" value="Phoenix" />
        {status.project && <FactRow mono label="Project" value={status.project} />}
      </FactList>
    </IntegrationCard>
  );
}
