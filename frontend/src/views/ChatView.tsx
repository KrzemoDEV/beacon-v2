import { useMatch, useOutletContext, useParams } from "react-router";
import { useAiStatus } from "../chat";
import { ConversationList } from "../components/chat/ConversationList";
import { ConversationPane } from "../components/chat/ConversationPane";
import { PlusIcon } from "../components/icons";
import { PageError } from "../components/shell";
import { Card, EmptyState, LinkButton, StatusPill } from "../components/ui";
import { TopbarActions } from "../components/TopbarActions";
import type { PanelContext } from "../PanelLayout";
import { useIsMobile } from "../useIsMobile";

/**
 * The chat with the orchestrator. On a desktop it is one card with two columns: the
 * conversations, and the open one (or, at `/chat` and `/chat/new`, a conversation not started
 * yet). Below 860 px it is one screen at a time: `/chat` the list, `/chat/new` a new
 * conversation, `/chat/:id` the conversation with a way back.
 *
 * The three routes render this one component, so starting a conversation does not remount the
 * page in the middle of its first answer.
 */
export function ChatView() {
  const { conversationId } = useParams();
  const { answersReady } = useOutletContext<PanelContext>();
  const starting = useMatch("/chat/new") !== null;
  const mobile = useIsMobile();
  const status = useAiStatus();
  const ai = status.data;

  const listScreen = conversationId === undefined && !starting;
  const unconfigured = ai !== undefined && !ai.configured;

  return (
    <div className="chat" data-screen={mobile ? (listScreen ? "list" : "conversation") : undefined}>
      {mobile && (
        <TopbarActions>
          <LinkButton to="/chat/new" variant={listScreen ? "primary" : "ghost"} size="lg" icon={<PlusIcon />}>
            New
          </LinkButton>
        </TopbarActions>
      )}
      {/* The desktop's page header names the endpoint's state beside the connection (a phone's
          conversation header has its own pill). */}
      {!mobile && ai?.configured && typeof ai.reachable === "boolean" && (
        <TopbarActions>
          <StatusPill
            tone={ai.reachable ? "done" : "error"}
            label={ai.reachable ? "orchestrator reachable" : "orchestrator offline"}
          />
        </TopbarActions>
      )}
      {status.error && (
        <PageError title="Could not reach the AI status" error={status.error} onRetry={() => void status.refetch()} />
      )}
      {mobile && listScreen && ai?.configured && (
        <div className="chat-talks">
          <p>
            Talks to <code>{ai.default_model}</code> by default
          </p>
          {ai.reachable === true && <StatusPill tone="done" label="reachable" />}
          {ai.reachable === false && <StatusPill tone="error" label="offline" />}
        </div>
      )}
      <Card flush className="chat-shell">
        {(!mobile || listScreen) && (
          <ConversationList current={conversationId} defaultModel={ai?.default_model} ready={answersReady} />
        )}
        {(!mobile || !listScreen) && (
          <section className="chat-pane" aria-label="Conversation">
            {unconfigured ? (
              <EmptyState tone="chat" title="AI is not configured">
                Set <code>BEACON_AI_BASE_URL</code> and <code>BEACON_AI_MODEL</code> in Beacon's
                environment to use the chat (see the README). Everything else in Beacon works
                without it.
              </EmptyState>
            ) : (
              <ConversationPane id={conversationId} />
            )}
          </section>
        )}
      </Card>
    </div>
  );
}
