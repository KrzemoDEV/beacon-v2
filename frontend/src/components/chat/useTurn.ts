import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { chatApi, type ConversationDetail, type Proposal, type TurnEvent } from "../../api/chat";
import { aiStatusKey, conversationKey, rereadConversation } from "../../chat";
import { followTurn } from "./followTurn";

/** A tool call of the turn being streamed. */
export type LiveTool = { id: string; name: string; preview: string; ok: boolean; running: boolean };

/** What the turn in progress has shown so far (before it is re-read from the server). */
export type Live = {
  text: string;
  tools: LiveTool[];
  proposals: Proposal[];
  status: "queued" | "thinking" | "loading_model" | null;
  model: string | null;
};

const EMPTY_LIVE: Live = { text: "", tools: [], proposals: [], status: "thinking", model: null };

/**
 * Where the conversation's turn stands: the message is on its way, the turn waits for a free slot,
 * the model answers, or it was told to stop. Null: nothing is open and a message can be sent.
 */
export type TurnPhase = "sending" | "queued" | "answering" | "stopping" | null;

/** The turn this page watches. */
type Watched = {
  conversationId: string;
  turnId: string;
  /** `turn.start_seq`: the messages after it tell the same story as the events. Null while queued. */
  startSeq: number | null;
  live: Live;
  /** Its last event was read and the conversation re-read: the stored copy has replaced `live`. */
  over: boolean;
};

/** A message on its way; `after` is the last message the conversation had. */
type Sent = { conversationId: string; text: string; after: number };

/** What went wrong, and where: it is not shown in another conversation or under a later turn. */
type Failure = { conversationId: string | undefined; turnId: string | null; text: string };

// These endings are a quiet line in the log (`turnEnding`), not a failure of the orchestrator.
const QUIET_ENDINGS = new Set(["cancelled", "interrupted", "turn_timeout"]);

/**
 * The turns of a conversation. The server runs them; this page only watches, whoever started the
 * turn: this tab, another one, a click on Approve, or this tab before a reload. So sending is only
 * "store the message", and every turn is then read the same way, from its first event.
 *
 * The server saves the answer as it grows, so while a turn is watched its stored messages (`seq`
 * after `start_seq`) are left out of `messages`: showing both would print it twice. `model` is the
 * choice made before the conversation existed.
 */
export function useTurn({
  id,
  conversation,
  model,
}: {
  id: string | undefined;
  conversation: ConversationDetail | undefined;
  model: string | null;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [watched, setWatched] = useState<Watched | null>(null);
  const [sent, setSent] = useState<Sent | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const stopping = useMutation({
    mutationFn: ({ conversationId, turnId }: { conversationId: string; turnId: string }) =>
      chatApi.stop(conversationId, turnId),
    // Awaited, so the button stays pressed until the conversation itself says `stopping`.
    onSettled: (_turn, _error, { conversationId }) => rereadConversation(queryClient, conversationId),
  });

  // Which turn to watch follows from the conversation. (State set while rendering, guarded by a
  // comparison, is React's way to do it without an effect.) A turn that is still watched is
  // finished first, also when the conversation already names the one queued behind it.
  const turn = conversation?.turn ?? null;
  if (watched !== null && watched.conversationId !== id) {
    setWatched(null);
  } else if (
    id !== undefined &&
    turn !== null &&
    conversation?.answering &&
    (watched === null || (watched.over && watched.turnId !== turn.turn_id))
  ) {
    setWatched({
      conversationId: id,
      turnId: turn.turn_id,
      startSeq: turn.start_seq,
      live: turn.status === "queued" ? { ...EMPTY_LIVE, status: "queued" } : EMPTY_LIVE,
      over: false,
    });
  } else if (
    // It was queued when it was found, and has started.
    watched !== null &&
    watched.startSeq === null &&
    watched.turnId === turn?.turn_id &&
    turn.start_seq !== null
  ) {
    setWatched({ ...watched, startSeq: turn.start_seq });
  }

  const watching = watched !== null && !watched.over;
  const turnId = watching ? watched.turnId : null;
  // Leaving the page or the conversation only stops the reading: the worker finishes the turn.
  useEffect(() => {
    if (id === undefined || turnId === null) return;
    const controller = new AbortController();
    const { signal } = controller;
    const change = (next: (current: Watched) => Watched) =>
      setWatched((current) => (current?.turnId === turnId ? next(current) : current));
    const isOver = () => {
      const stored = queryClient.getQueryData<ConversationDetail>(conversationKey(id));
      return stored !== undefined && !(stored.answering && stored.turn?.turn_id === turnId);
    };

    async function watch(conversationId: string, watchedId: string) {
      try {
        for await (const event of followTurn(conversationId, watchedId, { signal, isOver })) {
          if (signal.aborted) return;
          change((current) => ({ ...current, live: advance(current.live, event) }));
          const text = failureText(event);
          if (text !== null) setFailure({ conversationId, turnId: watchedId, text });
          if (event.event === "status" && event.data.state === "offline") {
            // Ask the endpoint now, so the page's offline notice and the composer follow.
            void chatApi
              .status(true)
              .then((status) => queryClient.setQueryData(aiStatusKey, status))
              .catch(() => undefined);
          }
        }
      } catch {
        // The turn cannot be watched any more; the conversation, read below, says how it stands.
      }
      if (signal.aborted) return;
      await rereadConversation(queryClient, conversationId);
      change((current) => ({ ...current, over: true }));
    }

    void watch(id, turnId);
    return () => controller.abort();
  }, [id, turnId, queryClient]);

  async function send(text: string) {
    setFailure(null);
    let target = id;
    if (target === undefined) {
      // The first message starts a conversation, titled after it.
      try {
        const created = await chatApi.create({ title: text.slice(0, 80), model });
        target = created.conversation_id;
      } catch (error) {
        setFailure({ conversationId: undefined, turnId: null, text: messageOf(error) });
        return;
      }
    }
    setSent({ conversationId: target, text, after: conversation?.messages.at(-1)?.seq ?? 0 });
    if (id === undefined) void navigate(`/chat/${target}`, { replace: true });
    try {
      await chatApi.send(target, text);
      await rereadConversation(queryClient, target);
      watchFailed(target);
    } catch (error) {
      setFailure({ conversationId: target, turnId: null, text: messageOf(error) });
    } finally {
      // A message sent meanwhile in another conversation is still on its way.
      setSent((current) => (current?.conversationId === target ? null : current));
    }
  }

  /**
   * A turn can fail before the conversation is read for the first time, so it is never seen as open.
   * Watch it anyway: why it failed is told by its events.
   */
  function watchFailed(conversationId: string) {
    const stored = queryClient.getQueryData<ConversationDetail>(conversationKey(conversationId));
    const failed = stored?.answering === false ? stored.turn : null;
    if (failed?.status !== "error") return;
    setWatched((current) =>
      current === null || (current.over && current.turnId !== failed.turn_id)
        ? { conversationId, turnId: failed.turn_id, startSeq: failed.start_seq, live: EMPTY_LIVE, over: false }
        : current,
    );
  }

  const stored = conversation?.messages ?? [];
  const sending = sent !== null && sent.conversationId === id ? sent : null;
  const delivered = sending !== null && stored.some((m) => m.role === "user" && m.seq > sending.after);
  const startSeq = watching ? watched.startSeq : null;
  // The turn as the conversation last described it: null until it has been read after a send.
  const open = turn !== null && (conversation?.answering || turn.turn_id === turnId) ? turn : null;
  const live = watching ? watched.live : EMPTY_LIVE;
  const stopRequested = open !== null && stopping.variables?.turnId === open.turn_id;

  let phase: TurnPhase = null;
  if (open !== null) {
    if (open.stopping || (stopRequested && stopping.isPending)) phase = "stopping";
    // The stream hears of the start before the conversation is read again.
    else phase = open.status === "queued" && live.status === "queued" ? "queued" : "answering";
  } else if (sending !== null || watching) {
    phase = "sending";
  }

  return {
    phase,
    /** The open turn, once the server has told about it. */
    open,
    live,
    /** The stored messages to show: without those the live turn shows. */
    messages: startSeq === null ? stored : stored.filter((m) => m.seq <= startSeq),
    /** Your message, until the server's copy of it has been read. */
    pendingText: sending !== null && !delivered ? sending.text : null,
    error:
      failure !== null &&
      failure.conversationId === id &&
      (failure.turnId === null || failure.turnId === watched?.turnId)
        ? failure.text
        : null,
    stopError: stopRequested && stopping.error ? stopping.error.message : null,
    send,
    stop: () => {
      if (id !== undefined && open !== null) stopping.mutate({ conversationId: id, turnId: open.turn_id });
    },
  };
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** The words of the red callout when this event says the model could not answer, else null. */
function failureText(event: TurnEvent): string | null {
  if (event.event === "error") {
    return QUIET_ENDINGS.has(event.data.kind) ? null : `${event.data.kind}: ${event.data.detail}`;
  }
  if (event.event !== "status") return null;
  if (event.data.state === "unconfigured") return "AI is not configured";
  if (event.data.state !== "offline") return null;
  return `The model endpoint does not answer: ${event.data.detail ?? "no reason given"}.`;
}

/** What the turn shows after one more event. */
function advance(live: Live, event: TurnEvent): Live {
  switch (event.event) {
    case "status": {
      const { state } = event.data;
      // "queued" is the first event of every turn, also of one that has long started: whether it
      // still waits is the conversation's to say.
      return state === "thinking" || state === "loading_model" ? { ...live, status: state } : live;
    }
    case "delta":
      return { ...live, status: null, text: live.text + event.data.text };
    case "tool_call": {
      const { id, name, args_preview: preview } = event.data;
      return { ...live, status: null, tools: [...live.tools, { id, name, preview, ok: true, running: true }] };
    }
    case "tool_result": {
      const { id, ok, preview } = event.data;
      return {
        ...live,
        status: "thinking",
        tools: live.tools.map((t) => (t.id === id ? { ...t, running: false, ok, preview } : t)),
      };
    }
    case "proposal":
      return { ...live, proposals: [...live.proposals, event.data] };
    case "done":
      return { ...live, status: null, model: event.data.model };
    case "error":
      return live;
  }
}
