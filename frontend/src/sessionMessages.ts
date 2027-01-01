import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, type SessionMessage, type SessionStatus } from "./api/client";
import type { ReplyBlocked } from "./api/sessions";

// Replies the operator sent to a session. A key of its own (not under
// ["sessions"]): a `session` frame on every event must not re-read them. A
// `session_message` frame from the stream invalidates the whole prefix, and
// only the lists on screen are re-read.
export const sessionMessagesKey = ["session-messages"] as const;
export const sessionMessagesOf = (sessionId: string) => ["session-messages", sessionId] as const;

// The stream announces every change, so this is only the fallback for a
// dropped frame; it runs only while a reply is still waiting.
const PENDING_REFRESH_MS = 15_000;

/** The server's limit on one reply, in characters (code points, as Python counts them). */
export const MAX_REPLY_CHARS = 4000;
/** The counter appears when this few characters are left. */
export const REMAINING_SHOWN_AT = 400;

/** Characters as the server counts them: an emoji is one, not two UTF-16 units. */
export function replyLength(text: string): number {
  return [...text].length;
}

export function hasPending(messages: SessionMessage[] | undefined): boolean {
  return messages?.some((m) => m.status === "pending") ?? false;
}

export function useSessionMessages(sessionId: string) {
  return useQuery({
    queryKey: sessionMessagesOf(sessionId),
    queryFn: () => api.sessionMessages(sessionId),
    refetchInterval: (query) => (hasPending(query.state.data) ? PENDING_REFRESH_MS : false),
  });
}

/** Put one message into the cached list (newest first), replacing the same id. */
function upsert(current: SessionMessage[] | undefined, message: SessionMessage): SessionMessage[] {
  const rest = (current ?? []).filter((m) => m.message_id !== message.message_id);
  const at = rest.findIndex((m) => Date.parse(m.created_at) < Date.parse(message.created_at));
  return at === -1 ? [...rest, message] : [...rest.slice(0, at), message, ...rest.slice(at)];
}

export function useSendSessionMessage(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (text: string) => api.sendSessionMessage(sessionId, text),
    onSuccess: (message) => {
      // Show it at once; the invalidation then confirms it with the server's list.
      queryClient.setQueryData<SessionMessage[]>(sessionMessagesOf(sessionId), (current) =>
        upsert(current, message),
      );
      void queryClient.invalidateQueries({ queryKey: sessionMessagesOf(sessionId) });
    },
  });
}

export function useCancelSessionMessage(sessionId: string, onCancelled?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (messageId: string) => api.cancelSessionMessage(sessionId, messageId),
    onSuccess: (message) => {
      queryClient.setQueryData<SessionMessage[]>(sessionMessagesOf(sessionId), (current) =>
        upsert(current, message),
      );
      // Here and not in `mutate`'s own callback: the row's Cancel button is
      // gone once the cache says "cancelled", and a callback on an unmounted
      // component never runs.
      onCancelled?.();
    },
    // Also on failure: a refused cancel usually means the reply was delivered
    // or expired meanwhile, and the list should say so.
    onSettled: () => queryClient.invalidateQueries({ queryKey: sessionMessagesOf(sessionId) }),
  });
}

/**
 * When a reply reaches the session, in words. The session's status (and its `tool`: omp closes an
 * open question for a reply) only changes the wording: sending is never blocked on it.
 */
export function deliveryHint(status: SessionStatus | undefined, tool = ""): string {
  switch (status) {
    case "waiting":
      return tool === "omp"
        ? "If omp is asking a question, your reply answers it within seconds and the session goes on. " +
            "A permission prompt is answered in its terminal; the reply then arrives with its next turn. " +
            "It expires after an hour."
        : "This session waits for an answer in its terminal (a permission prompt or a question). Your " +
            "reply arrives with its next turn; it expires after an hour.";
    case "ready":
    case "idle":
    case "done":
      return (
        "This session is not working now: the reply waits for its next prompt, or for the session " +
        "being resumed. It expires after an hour."
      );
    default:
      return (
        "Arrives at the end of the current turn or with the next prompt; a reply that has not " +
        "arrived after an hour expires."
      );
  }
}

/**
 * Why Reply is off (`SessionDetail.reply_blocked`), as a sentence. `tool` is "" for a session the
 * page does not hold (a task's page names one that has dropped out of the capped list).
 */
export function blockedReason(blocked: ReplyBlocked, tool: string): string {
  return blocked === "directives_off"
    ? "Replies to sessions are switched off in this Beacon."
    : `Beacon cannot send text to ${tool ? `a ${tool}` : "this"} session.`;
}

/**
 * What a refused reply (or a refused cancel) says, by the server's reason code. The server's own
 * wording names settings; the person needs to know what to do.
 */
export function replyRefusal(error: Error, tool: string): string {
  const code = error instanceof ApiError ? error.code : null;
  switch (code) {
    case "directives_off":
    case "tool_unsupported":
      return blockedReason(code, tool);
    case "secret_detected":
      return "The reply looks like it contains a secret. Remove it and send it again.";
    case "too_many_pending":
      return "Too many replies are already waiting for this session. Cancel one, or wait for its next turn.";
    case "reply_not_pending":
      return "That reply already reached the session, was cancelled or has expired.";
    default:
      return error.message;
  }
}

/** True when a reply in this much text is worth a "Show more" toggle. */
export function isLongReply(text: string): boolean {
  return text.length > 240 || text.split("\n").length > 4;
}

/** What the reply form and its Send button share (a button may sit outside the form, in a sheet's footer). */
export type ReplyDraft = {
  draft: string;
  edit: (value: string) => void;
  /** Characters left of the server's limit; negative when over it. */
  remaining: number;
  over: boolean;
  canSend: boolean;
  submit: () => void;
  sending: boolean;
  /** A reply was queued and the draft has not been edited since. */
  sent: boolean;
  /** Why the server refused the reply, in words; null when it did not. */
  refusal: string | null;
};

/**
 * The state of a reply being written: the draft, whether it can be sent, the request and what the
 * server said if it refused (in words: `replyRefusal`). `onSent` runs after the server took the
 * reply; the draft is cleared then (unless the person typed on meanwhile).
 */
export function useReplyDraft(sessionId: string, tool: string, onSent?: () => void): ReplyDraft {
  const send = useSendSessionMessage(sessionId);
  const [draft, setDraft] = useState("");
  const [sent, setSent] = useState(false);

  const text = draft.trim();
  const remaining = MAX_REPLY_CHARS - replyLength(text);
  const over = remaining < 0;
  const canSend = text !== "" && !over && !send.isPending;

  function submit() {
    if (!canSend) return;
    send.mutate(text, {
      onSuccess: () => {
        // Keep what was typed meanwhile; clear only the text that was sent.
        setDraft((current) => (current.trim() === text ? "" : current));
        setSent(true);
        onSent?.();
      },
    });
  }

  function edit(value: string) {
    setDraft(value);
    setSent(false);
    // A refusal is about the text that was sent: editing it clears the message.
    if (send.isError) send.reset();
  }

  return {
    draft,
    edit,
    remaining,
    over,
    canSend,
    submit,
    sending: send.isPending,
    sent,
    refusal: send.error ? replyRefusal(send.error, tool) : null,
  };
}
