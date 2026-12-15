import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, type SessionStatus, type SessionSummary } from "./api/client";
import { sessionsApi, type EventPage } from "./api/sessions";
import { sessionsKey, useSessions } from "./queries";
import { applySessionUpdate } from "./sessions";

// One session with its recent events. Under ["sessions"], so everything that
// invalidates the sessions (the stream's hello/resync, a project change)
// refreshes an open session page too. "detail" keeps it apart from
// ["sessions", "project", slug].
export const sessionKey = (sessionId: string) => ["sessions", "detail", sessionId] as const;

export function useSession(sessionId: string) {
  return useQuery({ queryKey: sessionKey(sessionId), queryFn: () => api.session(sessionId) });
}

// A session's activity, newest first, a few turns per page. Under the detail's key: whatever
// re-reads the page (a newer event, an Ack) re-reads the activity with it.
export const sessionEventsKey = (sessionId: string) => [...sessionKey(sessionId), "events"] as const;

/** How many turns one page of the activity holds; "Show older turns" loads the next page. */
export const TURNS_PER_PAGE = 3;

export function useSessionEvents(sessionId: string) {
  return useInfiniteQuery({
    queryKey: sessionEventsKey(sessionId),
    // `pageParam` is the cursor of the oldest event seen so far; none for the newest page.
    queryFn: ({ pageParam }) =>
      sessionsApi.events(sessionId, { turns: TURNS_PER_PAGE, before: pageParam }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

/** Newest first, the order the server sends. */
function newerFirst(a: { received_at: string; event_id: string }, b: { received_at: string; event_id: string }): number {
  return Date.parse(b.received_at) - Date.parse(a.received_at) || b.event_id.localeCompare(a.event_id);
}

/**
 * Read the newest events again and fold them into the first loaded page, leaving the older pages
 * (the ones "Show older turns" loaded) as they are: a new event is newer than all of them. The new
 * read can start later than the page it joins, so the two are merged, not replaced, and the page keeps
 * its own cursor to what is older. With nothing loaded yet the query is simply read.
 */
export async function refreshNewestEvents(queryClient: QueryClient, sessionId: string): Promise<void> {
  const key = sessionEventsKey(sessionId);
  if (!queryClient.getQueryData(key)) return queryClient.invalidateQueries({ queryKey: key });
  const fresh = await sessionsApi.events(sessionId, { turns: TURNS_PER_PAGE });
  queryClient.setQueryData<InfiniteData<EventPage, string | undefined>>(key, (data) => {
    if (!data || data.pages.length === 0) return data;
    const [first, ...older] = data.pages;
    const known = new Set(fresh.events.map((event) => event.event_id));
    const events = [...fresh.events, ...first.events.filter((event) => !known.has(event.event_id))].sort(newerFirst);
    return { ...data, pages: [{ events, next_cursor: first.next_cursor }, ...older] };
  });
}

// True counts (the list is capped) under ["sessions"], so a stream resync re-reads them too.
export const sessionStatsKey = [...sessionsKey, "stats"] as const;
// The lists a status tab asks the server for when the page's list is capped.
export const sessionsByStatusKey = [...sessionsKey, "status"] as const;
const STATS_REFRESH_MS = 30_000;
// A burst of `session` frames (each writes the list) asks for one re-read.
const STATS_DEBOUNCE_MS = 1_000;

/** The true session counts: the KPI tiles and the status tabs. Several tiles read it: one request. */
export function useSessionStats() {
  return useQuery({
    queryKey: sessionStatsKey,
    queryFn: sessionsApi.stats,
    refetchInterval: STATS_REFRESH_MS,
  });
}

/**
 * Keep what the server counts in step with the list the stream writes. A `session` frame changes
 * only the list in the cache, so the counts and the lists of the status tabs are re-read shortly
 * after the list changes. Mount it once, on the page that shows them: every list write (a frame,
 * the 30 s poll, an Ack) restarts one timer.
 */
export function useServerCountsFollowList() {
  const queryClient = useQueryClient();
  const listedAt = useSessions().dataUpdatedAt;
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const timer = window.setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: sessionStatsKey });
      void queryClient.invalidateQueries({ queryKey: sessionsByStatusKey });
    }, STATS_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [listedAt, queryClient]);
}

/**
 * The sessions with one status straight from the server, for a status tab whose list the main
 * one (capped at the newest page) cannot fill. Off unless `enabled`.
 */
export function useSessionsWithStatus(status: SessionStatus, enabled: boolean) {
  return useQuery({
    queryKey: [...sessionsByStatusKey, status] as const,
    queryFn: () => sessionsApi.byStatus(status),
    enabled,
  });
}

/**
 * Ack a session's alert. `seen` is the timestamp the panel displayed: the
 * server silences only events up to it, never one that arrived meanwhile.
 * The same mutation serves the monitor, the Needs you list and the session
 * page, so an Ack in one shows in all of them.
 */
export function useAckSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ sessionId, seen }: { sessionId: string; seen: string }) =>
      api.ack(sessionId, seen),
    onSuccess: (updated: SessionSummary) => {
      // In place: an Ack must not move the row away from under the pointer.
      queryClient.setQueryData<SessionSummary[]>(sessionsKey, (current) =>
        applySessionUpdate(current ?? [], updated, { inPlace: true }),
      );
      // The session itself, not the pages of its activity under the same key: an Ack adds no event.
      void queryClient.invalidateQueries({ queryKey: sessionKey(updated.session_id), exact: true });
      void queryClient.invalidateQueries({ queryKey: sessionStatsKey });
      void queryClient.invalidateQueries({ queryKey: sessionsByStatusKey });
    },
  });
}
