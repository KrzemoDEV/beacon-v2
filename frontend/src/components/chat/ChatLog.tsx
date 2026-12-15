import { Fragment, useEffect, useRef, useState } from "react";
import type { ChatMessage, Proposal } from "../../api/chat";
import { ProposalCard } from "../ProposalCard";
import { Button } from "../ui";
import { useIsMobile } from "../../useIsMobile";
import { ChevronDownIcon } from "../icons";
import { ChatMarkdown, OrchestratorMessage, StoredMessage, UserMessage } from "./Message";
import { ToolCallLine } from "./ToolCallLine";
import type { Live } from "./useTurn";

/** A longer conversation opens at its last messages; the older ones are one tap away. */
const WINDOW = 30;

/**
 * The conversation as a log: stored messages with the cards of the proposals their tool calls
 * made under them, then the turn in progress (your message, its tool lines, cards and the text
 * streamed so far). A log is a live region: a screen reader announces what is added, not the
 * whole list again, and the answer being written is `aria-busy` so it is read once, complete.
 */
export function ChatLog({
  messages,
  proposals,
  live,
  busy,
  pendingText,
  answeringElsewhere,
  modelName,
}: {
  messages: ChatMessage[];
  proposals: Proposal[];
  live: Live;
  /** This tab's turn is streaming. */
  busy: boolean;
  /** Your message of that turn, before the server's copy of it exists. */
  pendingText: string | null;
  /** A turn this tab did not start is running (its answer is not here yet). */
  answeringElsewhere: boolean;
  modelName: string | null;
}) {
  const mobile = useIsMobile();
  const bottom = useRef<HTMLDivElement>(null);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end" });
  }, [live.text, live.tools.length, messages.length, pendingText, answeringElsewhere]);

  // Cards sit under the answer whose tool call made them; the rest (made by a message not shown
  // yet) at the end.
  const shownIds = new Set(messages.map((m) => m.message_id));
  const liveIds = new Set(live.proposals.map((p) => p.proposal_id));
  const loose = proposals.filter(
    (p) => !(p.message_id && shownIds.has(p.message_id)) && !(busy && liveIds.has(p.proposal_id)),
  );

  // Which messages the log opens with. A waiting card is never folded away with its message.
  const firstWaiting = messages.findIndex((m) =>
    proposals.some((p) => p.message_id === m.message_id && p.status === "pending"),
  );
  const start = showAll ? 0 : Math.min(Math.max(0, messages.length - WINDOW), firstWaiting < 0 ? Infinity : firstWaiting);
  const lastAnswer = lastIndexWhere(messages, (m) => m.role === "assistant" && !!m.content);

  return (
    <div className="chat-log" role="log" aria-label="Messages">
        {start > 0 && (
          <Button
            variant="ghost"
            size={mobile ? "lg" : "sm"}
            className="chat-earlier"
            icon={<span className="chat-flip"><ChevronDownIcon /></span>}
            onClick={() => setShowAll(true)}
          >
            Show {start} earlier {start === 1 ? "message" : "messages"}
          </Button>
        )}
        {messages.slice(start).map((m, i) => (
          <Fragment key={m.message_id}>
            <StoredMessage message={m} proposals={proposals} last={start + i === lastAnswer} currentModel={modelName} />
            {proposals
              .filter((p) => p.message_id === m.message_id)
              .map((p) => (
                <ProposalCard key={p.proposal_id} proposal={p} />
              ))}
          </Fragment>
        ))}
        {loose.map((p) => (
          <ProposalCard key={p.proposal_id} proposal={p} />
        ))}
        {pendingText && <UserMessage text={pendingText} />}
        {busy && (
          <>
            {live.tools.map((t) => (
              <ToolCallLine key={t.id} name={t.name} preview={t.preview} ok={t.ok} running={t.running} />
            ))}
            {live.proposals.map((p) => (
              <ProposalCard key={p.proposal_id} proposal={latest(proposals, p)} />
            ))}
            {(live.text || live.status) && (
              <OrchestratorMessage model={live.model ?? modelName} streaming>
                {live.text && <ChatMarkdown text={live.text} tail={<span className="chat-cursor" aria-hidden="true" />} />}
                {live.status === "loading_model" && <span className="chat-hint">loading model…</span>}
                {live.status === "thinking" && !live.text && <span className="chat-hint">thinking…</span>}
                {!live.text && <span className="chat-cursor" aria-hidden="true" />}
              </OrchestratorMessage>
            )}
          </>
        )}
        {answeringElsewhere && (
          <OrchestratorMessage model={modelName} streaming>
            <span className="chat-hint">writing the answer…</span>
            <span className="chat-cursor" aria-hidden="true" />
          </OrchestratorMessage>
        )}
        <div ref={bottom} className="chat-bottom" />
      </div>
  );
}

/** The stored copy of a card streamed in this turn, once it has been re-read (an Approve in another tab changes it while the turn still runs). */
function latest(stored: Proposal[], streamed: Proposal): Proposal {
  return stored.find((p) => p.proposal_id === streamed.proposal_id) ?? streamed;
}

function lastIndexWhere<T>(items: T[], test: (item: T) => boolean): number {
  for (let i = items.length - 1; i >= 0; i--) if (test(items[i] as T)) return i;
  return -1;
}
