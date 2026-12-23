import { Fragment, useEffect, useRef, useState } from "react";
import type { ChatMessage, Proposal, Turn } from "../../api/chat";
import { ordinal, turnEnding, withDuration } from "../../chat";
import { useNow } from "../../tasks";
import { ProposalCard } from "../ProposalCard";
import { Button, type StatusTone } from "../ui";
import { useIsMobile } from "../../useIsMobile";
import { ChevronDownIcon } from "../icons";
import { ChatNotice } from "./ChatNotice";
import { ChatMarkdown, OrchestratorMessage, StoredMessage, UserMessage } from "./Message";
import { ToolCallLine } from "./ToolCallLine";
import type { Live, TurnPhase } from "./useTurn";
import { WorkerCallout } from "./WorkerCallout";

/** A longer conversation opens at its last messages; the older ones are one tap away. */
const WINDOW = 30;

/**
 * The conversation as a log: stored messages with the cards of the proposals their tool calls
 * made under them, then the turn in progress (your message, its tool lines, cards and the text
 * streamed so far, or its place in line), or how the last one was cut short. A log is a live region: a screen reader announces what is added, not the
 * whole list again, and the answer being written is `aria-busy` so it is read once, complete.
 */
export function ChatLog({
  messages,
  proposals,
  live,
  phase,
  turn,
  pendingText,
  modelName,
}: {
  messages: ChatMessage[];
  proposals: Proposal[];
  live: Live;
  phase: TurnPhase;
  /** The open turn, else the last one. */
  turn: Turn | null;
  /** Your message, before the server's copy of it exists. */
  pendingText: string | null;
  modelName: string | null;
}) {
  const mobile = useIsMobile();
  const bottom = useRef<HTMLDivElement>(null);
  const [showAll, setShowAll] = useState(false);
  const now = useNow(30_000);
  const busy = phase !== null;

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end" });
  }, [live.text, live.tools.length, messages.length, pendingText, phase]);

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

  const ending = !busy && turn ? turnEnding(turn) : null;
  // The model that answers is the one the turn was queued with. A phone's header names the
  // conversation's own already.
  const answeredBy = live.model ?? (busy ? turn?.model : null) ?? modelName;
  const liveModel = mobile && answeredBy === modelName ? null : answeredBy;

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
            <StoredMessage message={m} last={start + i === lastAnswer} currentModel={modelName} />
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
              <OrchestratorMessage
                model={liveModel}
                progress={progressPill(phase, turn, now)}
              >
                {phase === "queued" && <p className="chat-queued">{queuedLine(turn)}</p>}
                {live.text && <ChatMarkdown text={live.text} tail={<span className="chat-cursor" aria-hidden="true" />} />}
                {live.status === "loading_model" && <span className="chat-hint">loading model…</span>}
                {phase !== "queued" && live.status !== "loading_model" && live.status && !live.text && <span className="chat-hint">thinking…</span>}
                {phase !== "queued" && !live.text && <span className="chat-cursor" aria-hidden="true" />}
              </OrchestratorMessage>
            )}
            {phase === "queued" && <WorkerCallout />}
          </>
        )}
        {ending && <ChatNotice {...ending} />}
        <div ref={bottom} className="chat-bottom" />
      </div>
  );
}

/** The state of the answer being written, as a lamp and a word. */
function progressPill(phase: TurnPhase, turn: Turn | null, now: number): { tone: StatusTone; label: string } {
  if (phase === "queued" || phase === "stopping") return { tone: "idle", label: phase };
  const startedAt = phase === "answering" ? (turn?.started_at ?? null) : null;
  return { tone: "working", label: withDuration("answering", startedAt, now) };
}

function queuedLine(turn: Turn | null): string {
  const place = turn?.queue_position;
  return place ? `Waiting for a free slot. ${ordinal(place)} in line.` : "Waiting for a free slot.";
}

/** The stored copy of a card streamed in this turn, once it has been re-read (an Approve in another tab changes it while the turn still runs). */
function latest(stored: Proposal[], streamed: Proposal): Proposal {
  return stored.find((p) => p.proposal_id === streamed.proposal_id) ?? streamed;
}

function lastIndexWhere<T>(items: T[], test: (item: T) => boolean): number {
  for (let i = items.length - 1; i >= 0; i--) if (test(items[i] as T)) return i;
  return -1;
}
