import { useId, type ReactNode } from "react";
import type { SessionDetail } from "../../api/client";
import { blockedReason } from "../../sessionMessages";
import { messageLine, span } from "../../sessions";
import { AlertIcon, CheckIcon, ClockIcon, LockIcon, PauseIcon } from "../icons";
import { Button, Callout } from "../ui";
import { ReplyIcon } from "./icons";
import { QuestionForm } from "./QuestionForm";
import { ReplySheet } from "./ReplySheet";
import { AckButton } from "./SessionBits";

/** How the callout reads for a status: its hue, icon, title, the body and what to do. */
type Words = {
  tone: "ready" | "waiting" | "error" | "done" | "idle";
  icon: ReactNode;
  title: string;
  body: ReactNode;
  extra?: ReactNode;
};

function wordsFor(s: SessionDetail, age: string, mobile: boolean): Words | null {
  const line = messageLine(s);
  const text = (
    <p className="sess-now-text" data-mono={line.mono || undefined}>
      {line.text}
    </p>
  );
  // A question comes before "not reporting": a session on a form sends nothing while it waits, and
  // it still takes the answer.
  if (s.status === "waiting" && s.question) {
    return {
      tone: "waiting",
      icon: <PauseIcon />,
      title: `Waiting for your answer · ${age}`,
      body: (
        <QuestionForm
          key={s.question.event_id}
          sessionId={s.session_id}
          tool={s.tool}
          question={s.question}
          disabled={s.reply_blocked !== null}
          mobile={mobile}
        />
      ),
      extra: s.reply_blocked ? (
        <>
          Answer in the terminal on <strong>{s.machine}</strong>.
        </>
      ) : (
        <>
          Your answer closes the question in the terminal and the session goes on. It expires after an hour.
          {s.stale && (
            <>
              {" "}
              <strong>{s.machine}</strong> has not reported for {age}: if it is offline, the answer does not arrive.
            </>
          )}
        </>
      ),
    };
  }
  if (s.stale) {
    return {
      tone: "idle",
      icon: <ClockIcon />,
      title: `Not reporting · ${age}`,
      body: (
        <p className="sess-now-text">
          <strong>{s.machine}</strong> has not reported for {age}. It may be offline, or the session ended there.
        </p>
      ),
      extra: "What you see is the last thing it said. A reply waits until it reports again.",
    };
  }
  switch (s.status) {
    case "waiting": {
      // The server says what it waits for, from the hooks it sent (never from its text).
      const permission = s.waiting_for === "permission";
      return {
        tone: "waiting",
        icon: permission ? <LockIcon /> : <PauseIcon />,
        title: `${permission ? "Waiting for permission" : "Waiting for you"} · ${age}`,
        body: text,
        extra: permission ? (
          <>
            Answer it in the session&rsquo;s terminal on <strong>{s.machine}</strong>. A reply cannot answer a
            permission prompt: it reaches the session with its next turn.
          </>
        ) : s.tool === "omp" ? (
          "It waits for you in its terminal. If it is asking a question, a reply answers it and the session goes on; otherwise the reply reaches it with its next turn."
        ) : (
          "It waits for you in its terminal. A reply reaches it with its next turn."
        ),
      };
    }
    case "error":
      return {
        tone: "error",
        icon: <AlertIcon />,
        title: `Failed · ${age}`,
        body: text,
        extra: "Look at it in the session's terminal. A reply reaches the session with its next turn.",
      };
    case "ready":
      return {
        tone: "ready",
        icon: <ReplyIcon />,
        title: `Your turn · ${age}`,
        body: text,
        extra: s.alerting
          ? "It finished your prompt and waits for the next one. The session is still open: reply, or Ack to mark the answer as seen."
          : "You have seen this answer. The session is still open and waits for your next prompt.",
      };
    case "done":
      return {
        tone: "done",
        icon: <CheckIcon />,
        title: `Ended · ${age}`,
        body: text,
        extra: "The session has ended. A reply waits until it is resumed.",
      };
    case "idle":
      return {
        tone: "idle",
        icon: <PauseIcon />,
        title: `Idle · ${age}`,
        body: text,
        extra: "It has just started and waits for a prompt. A reply arrives with it.",
      };
    case "working":
      return null;
  }
}

/**
 * "Now": what the session needs from you, in the hue of its state: an answer to read, your turn
 * (lime), a permission prompt (amber), a failure (red), ended (green), idle or not reporting (grey). A working session has
 * none. On a phone it carries the Reply and Ack buttons (44 px high), because the page opens on it;
 * on a desktop the head has Ack and the Reply card is beside it.
 *
 * Reply is off when the server says so (`can_reply`): the button is unavailable and the sentence
 * under the text says why (it is the button's description).
 */
export function NowCallout({
  session: s,
  now,
  mobile,
}: {
  session: SessionDetail;
  now: number;
  mobile: boolean;
}) {
  const reasonId = useId();
  const age = span(Math.max(0, Math.round((now - Date.parse(s.last_event_received_at)) / 1000)));
  const words = wordsFor(s, age, mobile);
  if (words === null) return null;
  // A question has its own primary button (Send answer): Ack steps back, and why a reply is off
  // is said here, where the answer would be given.
  const asking = s.status === "waiting" && s.question !== null;
  const where = s.project ? `${s.machine} · ${s.project}` : s.machine;
  const reason = s.reply_blocked ? blockedReason(s.reply_blocked, s.tool) : null;
  return (
    <Callout
      tone={words.tone}
      title={words.title}
      icon={words.icon}
      extra={words.extra}
      actions={
        (mobile || s.alerting) && (
          <>
            {mobile && (
              <ReplySheet
                sessionId={s.session_id}
                where={where}
                status={s.status}
                tool={s.tool}
                blocked={s.reply_blocked}
                reasonId={reasonId}
              >
                {(props) => (
                  <Button {...props} size="lg" icon={<ReplyIcon />}>
                    Reply
                  </Button>
                )}
              </ReplySheet>
            )}
            {s.alerting && <AckButton session={s} variant={asking ? "ghost" : "primary"} size={mobile ? "lg" : "md"} />}
          </>
        )
      }
    >
      {words.body}
      {(mobile || asking) && reason && (
        <p id={reasonId} className="sess-reply-blocked">
          {reason}
        </p>
      )}
    </Callout>
  );
}
