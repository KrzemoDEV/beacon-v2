import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { type ChatMessage, chatApi, type Proposal, type TurnEvent } from "../../api/chat";
import { aiStatusKey, chatKey } from "../../chat";

/** A tool call of the turn being streamed. */
export type LiveTool = { id: string; name: string; preview: string; ok: boolean; running: boolean };

/** What the turn in progress has shown so far (before it is re-read from the server). */
export type Live = {
  text: string;
  tools: LiveTool[];
  proposals: Proposal[];
  status: "thinking" | "loading_model" | null;
  model: string | null;
};

const EMPTY_LIVE: Live = { text: "", tools: [], proposals: [], status: null, model: null };

/**
 * The turn this tab started: sends the message (creating the conversation first when there is
 * none), reads the answer as it streams and holds what it has shown until the server's stored copy
 * replaces it. One turn at a time: `busy` is true from the send until the stream ends.
 *
 * `messages` are the stored messages now; they are frozen as they were when the turn started,
 * because the server saves the answer as it grows and showing both the saved copy and the live
 * one would print it twice. `model` is the choice made before the conversation existed.
 */
export function useTurn({
  id,
  messages,
  model,
}: {
  id: string | undefined;
  messages: ChatMessage[];
  model: string | null;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<Live>(EMPTY_LIVE);
  const [frozen, setFrozen] = useState<ChatMessage[] | null>(null);
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  // The conversation the running turn belongs to.
  const streamingFor = useRef<string | null>(null);

  // A closed page only stops reading: the worker finishes the turn, and the conversation says
  // `answering` until it has.
  useEffect(() => () => abort.current?.abort(), []);
  // Moving to another conversation leaves the running turn behind. (Not on the first message of
  // a new one: that navigation is the turn's own.)
  useEffect(() => {
    if (streamingFor.current !== null && streamingFor.current !== id) abort.current?.abort();
    setError(null);
  }, [id]);

  async function send(text: string) {
    setError(null);
    let target = id;
    if (target === undefined) {
      // The first message starts a conversation, titled after it.
      try {
        const created = await chatApi.create({ title: text.slice(0, 80), model });
        target = created.conversation_id;
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        return;
      }
      streamingFor.current = target;
      void navigate(`/chat/${target}`, { replace: true });
    }
    setFrozen(messages);
    setPendingText(text);
    setLive({ ...EMPTY_LIVE, status: "thinking" });
    setBusy(true);
    const controller = new AbortController();
    abort.current = controller;
    streamingFor.current = target;
    try {
      for await (const event of chatApi.send(target, text, controller.signal)) {
        apply(event);
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
    } finally {
      streamingFor.current = null;
      setBusy(false);
      await queryClient.invalidateQueries({ queryKey: chatKey });
      setFrozen(null);
      setPendingText(null);
      setLive(EMPTY_LIVE);
    }
  }

  function apply(event: TurnEvent) {
    switch (event.event) {
      case "status":
        if (event.data.state === "offline") {
          setError(`The model endpoint does not answer: ${event.data.detail ?? "no reason given"}.`);
          // Ask the endpoint now, so the page's offline notice and the composer follow.
          void chatApi
            .status(true)
            .then((status) => queryClient.setQueryData(aiStatusKey, status))
            .catch(() => undefined);
        } else if (event.data.state === "unconfigured") {
          setError("AI is not configured");
        } else if (event.data.state === "queued") {
          // Every turn starts queued, most for an instant: it shows as "thinking", as set by send().
        } else {
          const state = event.data.state;
          setLive((l) => ({ ...l, status: state }));
        }
        break;
      case "delta":
        setLive((l) => ({ ...l, status: null, text: l.text + event.data.text }));
        break;
      case "tool_call": {
        const { id: callId, name, args_preview } = event.data;
        setLive((l) => ({
          ...l,
          status: null,
          tools: [...l.tools, { id: callId, name, preview: args_preview, ok: true, running: true }],
        }));
        break;
      }
      case "tool_result": {
        const { id: callId, ok, preview } = event.data;
        setLive((l) => ({
          ...l,
          status: "thinking",
          tools: l.tools.map((t) => (t.id === callId ? { ...t, running: false, ok, preview } : t)),
        }));
        break;
      }
      case "proposal": {
        const proposal = event.data;
        setLive((l) => ({ ...l, proposals: [...l.proposals, proposal] }));
        break;
      }
      case "done": {
        const { model: answeredBy } = event.data;
        setLive((l) => ({ ...l, status: null, model: answeredBy }));
        break;
      }
      case "error":
        setError(`${event.data.kind}: ${event.data.detail}`);
        break;
    }
  }

  return { busy, live, frozen, pendingText, error, send };
}
