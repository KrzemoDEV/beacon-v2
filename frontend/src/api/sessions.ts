import { request, type SessionStatus, type SessionSummary } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type SessionStats = components["schemas"]["SessionStats"];
export type EventPage = components["schemas"]["EventPage"];
export type ReplyBlocked = NonNullable<components["schemas"]["SessionDetail"]["reply_blocked"]>;

const session = (sessionId: string) => `/api/sessions/${encodeURIComponent(sessionId)}`;

export const sessionsApi = {
  /** True counts over every linked session, grouped by the database (the list is capped). */
  stats: () => request<SessionStats>("/api/sessions/stats"),
  /** The linked sessions with one status, filtered before the list's cap. */
  byStatus: (status: SessionStatus) =>
    request<SessionSummary[]>(`/api/sessions?${new URLSearchParams({ status })}`),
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
