import type { UseQueryResult } from "@tanstack/react-query";
import type { AiStatus } from "../../api/chat";
import { useCheckAiAgain } from "../../chat";
import { ago } from "../../sessions";
import { AlertIcon, SparkleIcon } from "../icons";
import { Callout, FactList, FactRow, StatusPill, Tag } from "../ui";
import { CheckAgain } from "./CheckAgain";
import { IntegrationCard, unreadIntegrationCard } from "./IntegrationCard";
import { ChipIcon } from "./icons";
import { useAppeared } from "./useAppeared";

/** The endpoint is set up and did not answer. */
export function aiFailing(status: AiStatus | undefined): boolean | undefined {
  return status && status.configured && status.reachable === false;
}

/**
 * Settings -> Integrations: the AI endpoint behind the chat, the summaries, the specs and the
 * search. Reachable, unreachable (red callout with the server's detail) or not configured (which
 * variables set it up). "Check again" asks the endpoint now.
 */
export function AiStatusCard({ query, phone }: { query: UseQueryResult<AiStatus>; phone: boolean }) {
  const check = useCheckAiAgain();
  const status = query.data;
  const failing = aiFailing(status);
  const announce = useAppeared(failing);
  const card = { title: "AI endpoint", caption: "Chat, summaries, specs and search", icon: <SparkleIcon /> };

  if (!status) {
    return unreadIntegrationCard({
      ...card,
      what: "the AI endpoint status",
      failed: query.isError,
      error: query.error,
      onRetry: () => void query.refetch(),
    });
  }
  if (!status.configured) {
    return (
      <IntegrationCard {...card} tone="idle" status={<StatusPill tone="idle" label="not configured" />}>
        <p className="settings-idle">
          No AI endpoint is set up, so the chat, the summaries and the search are off. Set <code>BEACON_AI_BASE_URL</code>{" "}
          and <code>BEACON_AI_MODEL</code> in Beacon's environment and restart; see the README.
        </p>
      </IntegrationCard>
    );
  }

  const pill = failing ? (
    <StatusPill tone="error" label="unreachable" />
  ) : status.reachable ? (
    <StatusPill tone="done" label="reachable" />
  ) : (
    <StatusPill tone="idle" label="not checked" />
  );
  // The two parts wrap between them, never inside: "backlog 0" is not split from its number.
  const embeddings = status.embed_model && (
    <>
      <span className="settings-nowrap">{status.embed_model}</span>
      {status.embed_backlog != null && (
        <>
          {" · "}
          <span className="settings-nowrap">backlog {status.embed_backlog}</span>
        </>
      )}
    </>
  );

  return (
    <IntegrationCard
      {...card}
      tone={failing ? "error" : status.reachable ? "done" : "idle"}
      status={pill}
      actions={
        <CheckAgain
          onCheck={() => check.mutate()}
          pending={check.isPending}
          error={check.error}
          checkedAt={status.checked_at}
          phone={phone}
          subject="the AI endpoint"
        />
      }
    >
      {failing && (
        <Callout
          tone="error"
          icon={<AlertIcon />}
          alert={announce}
          title={status.checked_at ? `Last check failed ${ago(status.checked_at)} ago` : "Last check failed"}
          extra="The chat, the summaries and the search wait for it; sessions, tasks and the audit log keep working. Beacon asks again every 30 s."
        >
          {status.detail ?? "The endpoint did not answer."}
        </Callout>
      )}
      <FactList className="settings-facts" labelWidth={96}>
        {status.default_model && <FactRow mono label="Chat model" value={status.default_model} />}
        {status.fast_model && <FactRow mono label="Fast model" value={status.fast_model} />}
        {embeddings && <FactRow mono label="Embeddings" value={embeddings} />}
      </FactList>
      {status.models.length > 0 && (
        <div>
          <p className="settings-kicker">Models offered · {status.models.length}</p>
          <ul className="settings-tags">
            {status.models.map((model) => (
              <li key={model}>
                <Tag mono icon={<ChipIcon />} title={model}>
                  {model}
                </Tag>
              </li>
            ))}
          </ul>
        </div>
      )}
    </IntegrationCard>
  );
}
