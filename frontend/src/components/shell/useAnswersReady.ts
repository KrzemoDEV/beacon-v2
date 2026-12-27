import { useCallback, useState } from "react";
import { matchPath } from "react-router";
import type { TurnStatus } from "../../api/chat";

/** A `chat_turn` frame of the live stream: a turn's status changed (ids only, never text). */
export type ChatTurnFrame = { conversation_id: string; turn_id: string; status: TurnStatus };

/**
 * The conversations whose answer finished while they were not on screen, the latest last. Opening
 * one takes it off. Kept in this tab only: a reload starts with none (owner decision).
 */
export function useAnswersReady(pathname: string) {
  const [ready, setReady] = useState<readonly string[]>([]);
  const open = matchPath("/chat/:conversationId", pathname)?.params.conversationId;
  // State set while rendering, guarded by a comparison: also drops the frame of the open conversation
  // before anything is drawn.
  if (open !== undefined && ready.includes(open)) setReady(ready.filter((id) => id !== open));

  const onChatTurn = useCallback(({ conversation_id: id, status }: ChatTurnFrame) => {
    if (status === "done") setReady((current) => [...current.filter((other) => other !== id), id]);
  }, []);
  return { ready, onChatTurn };
}
