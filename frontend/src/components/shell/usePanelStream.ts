import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type RefObject } from "react";
import { api, type SessionSummary } from "../../api/client";
import type { SessionStats } from "../../api/sessions";
import { chatKey } from "../../chat";
import { kbKey } from "../../kb";
import { ledgerHealthKey, ledgerKey } from "../../ledger";
import { pullListKey, pullPagesKey } from "../../pulls";
import { machinesKey, projectSessionsRootKey } from "../../queries";
import { reviewKey } from "../../reviews";
import { sessionMessagesKey } from "../../sessionMessages";
import { archivedSessionsKey, sessionKey, writeSessionStats, writeSessionUpdate } from "../../sessionQueries";
import { retryDelayMs } from "./autoRetry";
import { taskSpecKey, taskSpecsKey } from "../../taskSpecs";
import { tasksKey } from "../../tasks";
import { tldrKey, tldrsKey } from "../../tldr";
import type { ChatTurnFrame } from "./useAnswersReady";

export type Connection = "connecting" | "live" | "reconnecting";

/** The state of the stream and, while it is reconnecting, since when (a `Date.now()` value). */
type StreamState = { connection: Connection; reconnectingSince: number | null };

/**
 * The panel's one live stream (`EventSource` on /api/stream) and what each frame does to the
 * cache. It lives in the layout, not in a page, so it stays open while you move between pages
 * and the alert count and tab title keep following it.
 *
 * Frames carry ids, not content, so a frame invalidates the queries it concerns and whatever is on
 * screen re-reads them. A frame kind this code does not know is ignored, so the server can add new
 * ones. `pointerOverTable` is read by the session frames: rows then update in place. `onChatTurn` hears
 * of every chat turn that changed its status.
 */
export function usePanelStream(
  onLoggedOut: () => void,
  pointerOverTable: RefObject<boolean>,
  onChatTurn: (frame: ChatTurnFrame) => void,
): StreamState {
  const queryClient = useQueryClient();
  const [state, setState] = useState<StreamState>({ connection: "connecting", reconnectingSince: null });

  useEffect(() => {
    const invalidate = (queryKey: readonly unknown[]) => () =>
      void queryClient.invalidateQueries({ queryKey });
    const dataOf = (event: Event) => JSON.parse((event as MessageEvent<string>).data) as Record<string, unknown>;

    let source: EventSource;
    let stopped = false;
    let reopening: number | undefined;
    // Failures in a row since the stream was last live: how long to wait before opening it again.
    let failures = 0;

    function open() {
      source = new EventSource("/api/stream");
      const mine = source;

      // The server says hello on every (re)connect. Anything published while
      // we were disconnected was missed, so re-read everything on screen.
      source.addEventListener("hello", () => {
        failures = 0;
        setState({ connection: "live", reconnectingSince: null });
        void queryClient.invalidateQueries();
      });
      // The server lost its database LISTEN connection and got it back:
      // the stream stayed open, but updates may have been missed in between.
      source.addEventListener("resync", () => void queryClient.invalidateQueries());
      // One session changed: write it straight into the cache, no refetch.
      // A session without a project is removed from the list instead: the list
      // shows linked sessions only, and this frame is how the panel learns that
      // a repository left its project.
      source.addEventListener("session", (event) => {
        const { session } = dataOf(event) as { session: SessionSummary };
        writeSessionUpdate(queryClient, session, { inPlace: pointerOverTable.current });
        // The archived list re-reads whenever a session joins or leaves it.
        void queryClient.invalidateQueries({ queryKey: archivedSessionsKey, exact: true });
        if (session.project_id === null || session.archived_at !== null) {
          // It may still be open on its own page (which keeps working for any
          // stored session) or listed under the project it just left.
          void queryClient.invalidateQueries({ queryKey: sessionKey(session.session_id) });
          void queryClient.invalidateQueries({ queryKey: projectSessionsRootKey });
        }
      });
      // The server computes the true counts once per batch of changes and sends them right after
      // the `session` frames: written as they are, so nothing re-reads the counts.
      source.addEventListener("session_stats", (event) => {
        const { stats } = dataOf(event) as { stats: SessionStats };
        writeSessionStats(queryClient, stats);
      });
      // A task changed (from the panel, a session's report or the worker's lease sweep). The frame
      // names only the task, so re-read the board, the counts and any open task: every ["tasks", ...].
      // The review page shows its task's state too (it can be merged while the task is in review).
      source.addEventListener("task", () => {
        void queryClient.invalidateQueries({ queryKey: tasksKey });
        void queryClient.invalidateQueries({ queryKey: pullPagesKey });
      });
      // Pull requests changed (the sync, a review, a model run). The frame names them, or `null` when
      // there are too many: re-read the list, and only the pages it concerns (each read asks GitHub).
      source.addEventListener("pull", (event) => {
        const { pull_ids } = dataOf(event) as { pull_ids: string[] | null };
        void queryClient.invalidateQueries({ queryKey: pullListKey });
        if (pull_ids === null) void queryClient.invalidateQueries({ queryKey: pullPagesKey });
        else for (const id of pull_ids) void queryClient.invalidateQueries({ queryKey: reviewKey(id) });
      });
      // A ledger changed. The frame carries ids only (entries are untrusted
      // text), so re-read every ledger query: lists, review queue, health.
      source.addEventListener("ledger", invalidate(ledgerKey));
      // The KB link's state changed (a poll, a write, a conflict, an ADR page).
      // The frame holds no page content: re-read every KB query.
      // An `adr_draft` frame (a draft generated, failed, edited or published) also moves the
      // Review badge's ADR count: re-read the ledger health too.
      source.addEventListener("kb", (event) => {
        void queryClient.invalidateQueries({ queryKey: kbKey });
        if (dataOf(event).event === "adr_draft") void queryClient.invalidateQueries({ queryKey: ledgerHealthKey });
      });
      // A conversation changed (in another tab, or a continuation after an
      // Approve click). A proposal was made, decided, run or expired: its card
      // changes. Ids only: re-read the chat queries.
      source.addEventListener("chat", invalidate(chatKey));
      source.addEventListener("proposal", invalidate(chatKey));
      // A chat turn was queued, started or ended. A `chat` frame comes with it, so there is nothing
      // to re-read here: this is how the layout learns that an answer is ready.
      source.addEventListener("chat_turn", (event) => onChatTurn(dataOf(event) as ChatTurnFrame));
      // A reply to a session was sent, cancelled or delivered. The frame names
      // the session and the message, but a list is cheap to re-read: refresh
      // every reply list on screen.
      source.addEventListener("session_message", invalidate(sessionMessagesKey));
      // A machine was enrolled or revoked: the Machines page and the sidebar's count re-read the list.
      source.addEventListener("machine", invalidate(machinesKey));
      // An agent connected, dropped or was switched on or off: `MachineSummary.agent` is part of the
      // same list, so it re-reads it too. An action of an agent was queued or moved on: the same frame,
      // and an open action list is under the same key.
      source.addEventListener("agent", invalidate(machinesKey));
      // A task's execution spec changed (a draft finished, failed or was edited). The frame names
      // the spec: re-read that one, or every spec when it does not.
      source.addEventListener("task_spec", (event) => {
        const { spec_id } = dataOf(event);
        const queryKey = typeof spec_id === "string" ? taskSpecKey(spec_id) : taskSpecsKey;
        void queryClient.invalidateQueries({ queryKey });
      });
      // A summary was queued, started, written or failed.
      source.addEventListener("tldr", (event) => {
        const { tldr_id } = dataOf(event) as { tldr_id: string };
        void queryClient.invalidateQueries({ queryKey: tldrKey(tldr_id) });
      });
      // A text that has a summary changed: whether the summary is out of date is the server's to say.
      for (const kind of ["task", "task_spec", "pull", "ledger", "kb"]) source.addEventListener(kind, invalidate(tldrsKey));
      // The browser's own retry cannot see the HTTP status, so ask whether the failure is an expired
      // login rather than a network blip.
      source.onerror = () => {
        // Every failed retry fires this again: the first one fixes the "since".
        setState((current) =>
          current.connection === "reconnecting"
            ? current
            : { connection: "reconnecting", reconnectingSince: Date.now() },
        );
        api
          .me()
          .then((auth) => {
            if (!auth.authenticated) onLoggedOut();
          })
          .catch(() => undefined);
        // A network drop leaves the stream CONNECTING: the browser retries by itself. An HTTP error
        // answer (a proxy's 502 while the server restarts) closes it for good, and nothing would
        // ever bring it back: open a new one, waiting longer each time like the gate's retry.
        if (mine.readyState === EventSource.CLOSED && !stopped) {
          mine.close();
          failures += 1;
          reopening = window.setTimeout(open, retryDelayMs(failures));
        }
      };
    }

    open();
    return () => {
      stopped = true;
      window.clearTimeout(reopening);
      source.close();
    };
  }, [queryClient, onLoggedOut, pointerOverTable, onChatTurn]);

  return state;
}
