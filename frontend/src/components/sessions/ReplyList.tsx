import { useId, useRef, useState } from "react";
import type { Answer, MessageStatus, SessionMessage } from "../../api/client";
import { ago } from "../../sessions";
import {
  isLongReply,
  replyRefusal,
  useCancelSessionMessage,
  useSessionMessages,
} from "../../sessionMessages";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { XIcon } from "../icons";
import { PageError } from "../shell";
import { Button, EmptyState, Skeleton, StatusPill, type StatusTone } from "../ui";

// The pill of each status of a reply: pending is on its way, delivered arrived, expired never did.
const PILLS: Record<MessageStatus, StatusTone> = {
  pending: "working",
  delivered: "done",
  expired: "waiting",
  cancelled: "idle",
};

/**
 * The replies sent to a session, newest first, each with its status and when. `heading` draws the
 * small "Replies sent · 2" above the list (inside the reply card); leave it out where the caller
 * has a section header of its own. `tool` is only for the words of a refused cancel.
 */
export function ReplyList({
  sessionId,
  tool,
  heading = false,
}: {
  sessionId: string;
  tool: string;
  heading?: boolean;
}) {
  const query = useSessionMessages(sessionId);
  const now = useNow(10_000);
  const headingId = useId();

  if (query.error && !query.data) {
    return (
      <PageError title="Could not load the replies" error={query.error} onRetry={() => void query.refetch()} />
    );
  }
  if (!query.data) return <Skeleton kind="row" count={2} label="Loading the replies" />;
  return (
    <div className="sess-replies">
      {heading && (
        <h3 id={headingId} className="sess-kicker">
          Replies sent · {query.data.length}
        </h3>
      )}
      {query.data.length === 0 ? (
        <EmptyState size="sm" title="No replies yet">
          What you send to this session is listed here, with whether it arrived.
        </EmptyState>
      ) : (
        <ul className="sess-reply-list" aria-labelledby={heading ? headingId : undefined} aria-label={heading ? undefined : "Replies sent"}>
          {query.data.map((message) => (
            <ReplyItem key={message.message_id} message={message} tool={tool} now={now} />
          ))}
        </ul>
      )}
    </div>
  );
}

function ReplyItem({ message, tool, now }: { message: SessionMessage; tool: string; now: number }) {
  const item = useRef<HTMLLIElement>(null);
  return (
    // tabIndex -1: not in the tab order, but focus can be sent here after a cancel, when the
    // button that had it is gone.
    <li className="sess-reply-item" ref={item} tabIndex={-1} data-dim={message.status === "expired" || message.status === "cancelled" || undefined}>
      <div className="sess-reply-head">
        <StatusPill tone={PILLS[message.status]} label={message.status} />
        <span className="sess-reply-meta">
          sent <time dateTime={message.created_at}>{ago(message.created_at, now)} ago</time>
          {message.status === "delivered" && message.delivered_at && (
            <>
              {" "}
              · delivered <time dateTime={message.delivered_at}>{ago(message.delivered_at, now)} ago</time>
            </>
          )}
          {message.status === "pending" && " · waiting for the session"}
          {message.status === "expired" && " · never reached the session"}
          {message.status === "cancelled" && " · you took it back before it arrived"}
        </span>
        {message.status === "pending" && (
          <CancelButton message={message} tool={tool} onCancelled={() => item.current?.focus()} />
        )}
      </div>
      {message.answers ? <Answers answers={message.answers} /> : <ReplyText text={message.text} />}
    </li>
  );
}

function CancelButton({
  message,
  tool,
  onCancelled,
}: {
  message: SessionMessage;
  tool: string;
  onCancelled: () => void;
}) {
  const cancel = useCancelSessionMessage(message.session_id, onCancelled);
  const size = useIsMobile() ? "lg" : "sm";
  return (
    <>
      <span className="sess-reply-cancel">
      <Button
        variant="danger"
        size={size}
        icon={<XIcon />}
        loading={cancel.isPending}
        aria-label={`Cancel reply: ${preview(message.answers ? message.answers.flatMap((a) => a.answer).join(", ") : message.text)}`}
        onClick={() => cancel.mutate(message.message_id)}
      >
        Cancel
      </Button>
      </span>
      {cancel.error && <span role="alert" className="sess-reply-error">{replyRefusal(cancel.error, tool)}</span>}
    </>
  );
}

/** The start of a reply, enough to tell replies apart in a button's name. */
function preview(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > 40 ? `${flat.slice(0, 40)}…` : flat;
}

/** How many answers of a form are listed before "Show all". */
const ANSWERS_SHOWN = 4;

/**
 * The answer to a question form: each question with what was chosen, instead of the JSON the
 * session reads. The questions are the machine's text, as text; long ones are cut until asked for.
 */
function Answers({ answers }: { answers: Answer[] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const more = answers.length > ANSWERS_SHOWN;
  const long = more || answers.some((a) => [a.question, ...a.answer].some(isLongReply));
  const size = useIsMobile() ? "lg" : "sm";
  return (
    <>
      <dl id={id} className="sess-reply-answers" data-clamped={(long && !open) || undefined}>
        {(open ? answers : answers.slice(0, ANSWERS_SHOWN)).map((a, i) => (
          <div key={i}>
            <dt>{a.question}</dt>
            {a.answer.length === 0 && <dd data-empty>Nothing chosen</dd>}
            {a.answer.map((text, j) => (
              <dd key={j}>{text}</dd>
            ))}
          </div>
        ))}
      </dl>
      {long && (
        <Button variant="ghost" size={size} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
          {open ? "Show less" : more ? `Show all ${answers.length} answers` : "Show more"}
        </Button>
      )}
    </>
  );
}

/** The reply as plain text (it is the operator's own, never markup), cut short until asked for. */
function ReplyText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const long = isLongReply(text);
  const size = useIsMobile() ? "lg" : "sm";
  return (
    <>
      <p id={id} className="sess-reply-text" data-clamped={(long && !open) || undefined}>
        {text}
      </p>
      {long && (
        <Button variant="ghost" size={size} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show more"}
        </Button>
      )}
    </>
  );
}
