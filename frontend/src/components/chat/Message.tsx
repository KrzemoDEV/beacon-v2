import { type ReactNode, useMemo, useState } from "react";
import type { ChatMessage } from "../../api/chat";
import { describeNotice, isLongAnswer, shortTime, toolLine, tokenSummary } from "../../chat";
import { parseMarkdown } from "../../eventText";
import { useIsMobile } from "../../useIsMobile";
import { SparkleIcon } from "../icons";
import { Markdown } from "../Markdown";
import { SummaryBlock } from "../tldr/SummaryBlock";
import { Button, StatusPill, type StatusTone } from "../ui";
import { ChatNotice } from "./ChatNotice";
import { ToolCallLine } from "./ToolCallLine";

/**
 * The model's answer as formatted Markdown. The model writes Markdown, and
 * what it writes may echo untrusted session text, so it goes through the same
 * text-only parser as every other reported text: no HTML, no links. `tail` is
 * the streaming cursor, which stays at the end of the last block while the
 * answer grows (an unfinished fence or table is read as far as it goes).
 */
export function ChatMarkdown({ text, tail }: { text: string; tail?: ReactNode }) {
  const blocks = useMemo(() => parseMarkdown(text, { headings: true }), [text]);
  return <Markdown blocks={blocks} tail={tail} />;
}

/**
 * An answer of the orchestrator: the spark avatar, "Orchestrator", the model, the time and what
 * it cost, then the text. While a turn is open the same shell shows the streamed text with a
 * `progress` pill (answering, queued, stopping) and a cursor at its end. On a phone a long, finished answer is cut after a
 * few lines (`clamp`) until "Show the whole answer".
 */
export function OrchestratorMessage({
  model,
  at,
  tokens,
  state,
  progress,
  clamp = false,
  summary,
  children,
}: {
  model: string | null;
  at?: string;
  tokens?: string | null;
  state?: string;
  /** The answer is not finished: where it stands. */
  progress?: { tone: StatusTone; label: string };
  clamp?: boolean;
  /** Above the text and never cut with it. */
  summary?: ReactNode;
  children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(false);
  const cut = clamp && !expanded;
  return (
    // aria-busy until it is finished: a screen reader waits for the finished
    // answer instead of re-reading the message on every new word.
    <div className="chat-answer" aria-busy={progress ? true : undefined}>
      <span className="chat-avatar" aria-hidden="true">
        <SparkleIcon />
      </span>
      <div className="chat-answer-main">
        <p className="chat-answer-head">
          <span className="chat-who">Orchestrator</span>
          {/* ADR-033: every answer says which model wrote it (a phone's header may say it for all). */}
          {[
            model && <span key="model" className="chat-meta">{model}</span>,
            at && (
              <time key="time" className="chat-meta" dateTime={at}>
                {shortTime(at)}
              </time>
            ),
            // Cut short, by Stop, a limit or a restart of the worker: what is here is not the whole answer.
            state === "interrupted" && <span key="state" className="chat-meta">incomplete</span>,
            tokens && <span key="tokens" className="chat-meta chat-meta-tokens">{tokens}</span>,
          ]
            .filter(Boolean)
            .flatMap((item, i) =>
              i === 0
                ? [item]
                : [
                    <span key={`dot${i}`} className="chat-meta" aria-hidden="true">
                      ·
                    </span>,
                    item,
                  ],
            )}
          {progress && <StatusPill {...progress} />}
          {state === "error" && <StatusPill tone="error" label="error" />}
        </p>
        {summary}
        <div className="chat-answer-body" data-clamped={cut || undefined}>
          {children}
        </div>
        {clamp && (
          <Button
            variant="link"
            size="lg"
            className="chat-more"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? "Show less" : "Show the whole answer"}
          </Button>
        )}
      </div>
    </div>
  );
}

/** One of your messages: a bubble at the right, the time under it. */
export function UserMessage({ text, at }: { text: string; at?: string }) {
  return (
    // Not announced as it is added: you typed it, and the stored copy that replaces the pending one
    // at the end of a turn would otherwise be read out a second time.
    <div className="chat-user" aria-live="off">
      <div className="chat-user-bubble">
        <span className="visually-hidden">You:</span>
        {text}
      </div>
      {at && (
        <time className="chat-meta" dateTime={at}>
          {shortTime(at)}
        </time>
      )}
    </div>
  );
}

/**
 * One stored message of a conversation, by its role. `last`: the newest message of the
 * conversation, which a phone does not cut (it is what you came to read).
 */
export function StoredMessage({
  message,
  last,
  currentModel = null,
}: {
  message: ChatMessage;
  last: boolean;
  /** The model the conversation talks to now. A phone's header names it, so an answer by that
   *  model does not repeat it on its meta line (one that another model wrote still names it). */
  currentModel?: string | null;
}) {
  const mobile = useIsMobile();
  if (message.role === "tool") {
    const line = toolLine(message);
    return (
      <ToolCallLine
        name={message.tool_name ?? "tool"}
        preview={line.preview}
        ok={line.ok}
        untrusted={message.untrusted}
        content={message.content}
      />
    );
  }
  if (message.role === "action_result") {
    const notice = describeNotice(message.notice);
    return <ChatNotice tone={notice.tone} text={notice.text} at={message.created_at} />;
  }
  if (message.role === "assistant" && !message.content) {
    // Only tool calls; their results show as lines.
    if (message.state === "complete") return null;
    return <p className="chat-hint">(no answer: {message.state})</p>;
  }
  if (message.role === "user") {
    return <UserMessage text={message.content ?? ""} at={message.created_at} />;
  }
  const text = message.content ?? "";
  return (
    <OrchestratorMessage
      model={mobile && currentModel != null && message.model === currentModel ? null : message.model}
      at={message.created_at}
      tokens={tokenSummary(message.prompt_tokens, message.completion_tokens)}
      state={message.state}
      clamp={mobile && !last && isLongAnswer(text)}
      summary={
        message.state === "complete" && (
          <SummaryBlock
            kind="chat_answer"
            source={message.message_id}
            chars={text.length}
            place="card"
            level={3}
            title="Summary of the answer"
            actionName={`Summarize the answer of ${shortTime(message.created_at)}`}
          />
        )
      }
    >
      <ChatMarkdown text={text} />
    </OrchestratorMessage>
  );
}
