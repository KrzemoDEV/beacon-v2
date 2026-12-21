import { request, type SessionStatus, type SessionSummary } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type SessionStats = components["schemas"]["SessionStats"];
export type EventPage = components["schemas"]["EventPage"];
export type ReplyBlocked = NonNullable<components["schemas"]["SessionDetail"]["reply_blocked"]>;
export type ArchiveResult = components["schemas"]["ArchiveResult"];
export type KillOutcome = NonNullable<ArchiveResult["kill"]>;
export type CloseResult = components["schemas"]["CloseResult"];

/** What the server filters the list by, before its cap; both together when both are given. */
export type SessionFilter = { status?: SessionStatus; machine?: string };

const session = (sessionId: string) => `/api/sessions/${encodeURIComponent(sessionId)}`;

export const sessionsApi = {
  /** True counts over every linked session, grouped by the database (the list is capped). */
  stats: () => request<SessionStats>("/api/sessions/stats"),
  /** The linked sessions with one status and/or on one machine, filtered before the list's cap. */
  filtered: ({ status, machine }: SessionFilter) => {
    const query = new URLSearchParams();
    if (status) query.set("status", status);
    if (machine) query.set("machine", machine);
    return request<SessionSummary[]>(`/api/sessions?${query}`);
  },
  /** The archived sessions, newest activity first (the live list leaves them out). */
  archived: () => request<SessionSummary[]>("/api/sessions?archived=true"),
  /**
   * Archive a session: it leaves the live lists, its task goes back to the queue, and its machine's
   * agent is asked to end it. Always archives; `kill` says what happened on the machine.
   */
  archive: (sessionId: string) => request<ArchiveResult>(`${session(sessionId)}/archive`, { method: "POST" }),
  /**
   * End an archived session Beacon started: its machine's agent stops it and removes its terminal
   * (tmux session). 409 for a session that is not archived or that a person started.
   */
  close: (sessionId: string) => request<CloseResult>(`${session(sessionId)}/close`, { method: "POST" }),
  unarchive: (sessionId: string) =>
    request<SessionSummary>(`${session(sessionId)}/unarchive`, { method: "POST" }),
  /**
   * A session's events, newest first: back to and including the `turns`-th most recent prompt
   * (older than the `before` cursor when given). `next_cursor` is the `before` of the next page.
   */
  events: (sessionId: string, { turns, before }: { turns: number; before?: string }) => {
    const query = new URLSearchParams({ turns: String(turns) });
    if (before) query.set("before", before);
    return request<EventPage>(`${session(sessionId)}/events?${query}`);
  },
};
