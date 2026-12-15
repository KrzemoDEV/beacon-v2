import { useId, type ReactNode } from "react";
import type { SessionDetail } from "../../api/client";
import { blockedReason } from "../../sessionMessages";
import { messageLine, span } from "../../sessions";
import { AlertIcon, CheckIcon, ClockIcon, LockIcon, PauseIcon } from "../icons";
import { Button, Callout } from "../ui";
import { ReplyIcon } from "./icons";
import { ReplySheet } from "./ReplySheet";
import { AckButton } from "./SessionBits";

/** How the callout reads for a status: its hue, icon, title, the body and what to do. */
type Words = {
  tone: "waiting" | "error" | "done" | "idle";
  icon: ReactNode;
  title: string;
  body: ReactNode;
  extra?: ReactNode;
};

/**
 * Whether the session waits on a permission prompt, from the hooks it sent and nothing it wrote: a
 * `PermissionRequest` among the newest events (its notice follows it), or a tool call that is the
 * newest event of a waiting session. The text of a message never decides: a session could use the
 * word "permission", or avoid it, to make a prompt look like something else.
 */
function asksPermission(session: Pick<SessionDetail, "status" | "recent_events">): boolean {
  const [newest] = session.recent_events;
  if (newest?.hook_event_name === "PreToolUse") return session.status === "waiting";
  for (const event of session.recent_events) {
    if (event.hook_event_name === "PermissionRequest") return true;
    if (event.hook_event_name !== "Notification") return false;
  }
  return false;
}

function wordsFor(s: SessionDetail, age: string): Words | null {
  const line = messageLine(s);
  const text = (
    <p className="sess-now-text" data-mono={line.mono || undefined}>
      {line.text}
    </p>
  );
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
      const permission = asksPermission(s);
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
    case "done":
      return {
        tone: "done",
        icon: <CheckIcon />,
        title: `Finished · ${age}`,
        body: text,
        extra: "The session has ended. A reply waits until it is resumed.",
      };
    case "idle":
      return {
        tone: "idle",
        icon: <PauseIcon />,
        title: `Idle · ${age}`,
        body: text,
        extra: "It is waiting for the next prompt. A reply arrives with it.",
      };
    case "working":
      return null;
  }
}

/**
 * "Now": what the session needs from you, in the hue of its state: a permission prompt (amber), a
 * failure (red), an answer to read (green), idle or not reporting (grey). A working session has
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
  const words = wordsFor(s, age);
  if (words === null) return null;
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
            {s.alerting && <AckButton session={s} size={mobile ? "lg" : "md"} />}
          </>
        )
      }
    >
      {words.body}
      {mobile && reason && (
        <p id={reasonId} className="sess-reply-blocked">
          {reason}
        </p>
      )}
    </Callout>
  );
}
