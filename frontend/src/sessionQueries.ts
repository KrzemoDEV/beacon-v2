import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { api, type SessionSummary } from "./api/client";
import { sessionsApi, type EventPage, type SessionFilter, type SessionStats } from "./api/sessions";
import { sessionsKey } from "./queries";
import { STATUS_ORDER, applySessionUpdate, sortSessions } from "./sessions";
import { tasksKey } from "./tasks";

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
// The lists the server filters (a status tab, a machine) when the page's list is capped.
export const filteredSessionsKey = [...sessionsKey, "filtered"] as const;
const filteredKey = ({ status, machine }: SessionFilter) =>
  [...filteredSessionsKey, status ?? null, machine ?? null] as const;

/**
 * The true session counts: the KPI tiles and the status tabs. Several tiles read it: one request.
 * Nothing polls it: the stream's `session_stats` frame writes it after every change (see
 * `writeSessionStats`), and the stream's `hello` and `resync` re-read it, which covers every way a
 * frame can be missed. The counts hold no clock (staleness is not among the ones the panel shows).
 */
export function useSessionStats() {
  return useQuery({ queryKey: sessionStatsKey, queryFn: sessionsApi.stats });
}

/**
 * The counts a `session_stats` frame carries: written as they are, no re-read. A frame is newer
 * than any read already on its way (a `hello` or an Ack started one), and `setQueryData` does not
 * stop that read: it would answer later with the older counts and replace the frame's. Cancelling
 * it after the write keeps the frame's counts (the cancel restores the state the write made).
 */
export function writeSessionStats(queryClient: QueryClient, stats: SessionStats): void {
  queryClient.setQueryData<SessionStats>(sessionStatsKey, stats);
  void queryClient.cancelQueries({ queryKey: sessionStatsKey, exact: true });
}

function matches(session: SessionSummary, { status, machine }: SessionFilter): boolean {
  return (status === undefined || session.status === status) && (machine === undefined || session.machine === machine);
}

/** The filter a filtered list's key was made from (`filteredKey`). */
function filterOf(key: readonly unknown[]): SessionFilter {
  const [, , status, machine] = key;
  return {
    status: STATUS_ORDER.find((candidate) => candidate === status),
    machine: typeof machine === "string" ? machine : undefined,
  };
}

/**
 * Write one changed session into every list in the cache: the page's own, and each filtered list
 * that holds it or should (a session that stopped matching its filter leaves it). A frame then
 * keeps all of them current, so none is re-read. `inPlace` keeps rows where they are (the pointer
 * is over the table).
 */
export function writeSessionUpdate(
  queryClient: QueryClient,
  updated: SessionSummary,
  { inPlace = false }: { inPlace?: boolean } = {},
): void {
  queryClient.setQueryData<SessionSummary[]>(sessionsKey, (current) =>
    applySessionUpdate(current ?? [], updated, { inPlace }),
  );
  for (const { queryKey } of queryClient.getQueryCache().findAll({ queryKey: filteredSessionsKey })) {
    queryClient.setQueryData<SessionSummary[]>(queryKey, (current) => {
      if (current === undefined) return current;
      if (!matches(updated, filterOf(queryKey))) return current.filter((s) => s.session_id !== updated.session_id);
      return applySessionUpdate(current, updated, { inPlace });
    });
  }
}

/**
 * Put every session list back in newest-first order: the page's own and each filtered one. While
 * the pointer is over the table `writeSessionUpdate({ inPlace })` leaves rows where they are in all
 * of them, so all of them catch up when it leaves.
 */
export function sortSessionLists(queryClient: QueryClient): void {
  const sort = (current: SessionSummary[] | undefined) => current && sortSessions(current);
  queryClient.setQueryData<SessionSummary[]>(sessionsKey, sort);
  for (const { queryKey } of queryClient.getQueryCache().findAll({ queryKey: filteredSessionsKey })) {
    queryClient.setQueryData<SessionSummary[]>(queryKey, sort);
  }
}

/**
 * The sessions the server filters, for a tab or a machine whose list the main one (capped at the
 * newest page) cannot fill. Off unless `enabled`. Kept current by `writeSessionUpdate`.
 */
export function useFilteredSessions(filter: SessionFilter, enabled: boolean) {
  return useQuery({
    queryKey: filteredKey(filter),
    queryFn: () => sessionsApi.filtered(filter),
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
      writeSessionUpdate(queryClient, updated, { inPlace: true });
      // The session itself, not the pages of its activity under the same key: an Ack adds no event.
      void queryClient.invalidateQueries({ queryKey: sessionKey(updated.session_id), exact: true });
      // The counts: the server also sends them after the change, this one is for the tab that acked.
      void queryClient.invalidateQueries({ queryKey: sessionStatsKey });
    },
  });
}

// The archived sessions (`?archived=true`): a list of its own, read only while it is shown.
export const archivedSessionsKey = [...sessionsKey, "archived"] as const;

export function useArchivedSessions(enabled: boolean) {
  return useQuery({ queryKey: archivedSessionsKey, queryFn: sessionsApi.archived, enabled });
}

/** After an archive or an unarchive: every list, the session's page and the counts. */
function afterArchiveChange(queryClient: QueryClient, updated: SessionSummary): void {
  // An archived session leaves the live lists (`applySessionUpdate`); an unarchived one joins them.
  writeSessionUpdate(queryClient, updated);
  void queryClient.invalidateQueries({ queryKey: sessionKey(updated.session_id), exact: true });
  void queryClient.invalidateQueries({ queryKey: archivedSessionsKey, exact: true });
  void queryClient.invalidateQueries({ queryKey: sessionStatsKey });
}

/**
 * Archive a session. It always archives; the result's `kill` says whether its machine was asked to
 * end it. The task it held goes back to the queue, so the tasks are re-read too.
 */
export function useArchiveSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => sessionsApi.archive(sessionId),
    onSuccess: (result) => {
      afterArchiveChange(queryClient, result.session);
      void queryClient.invalidateQueries({ queryKey: tasksKey });
    },
  });
}

/** Close an archived session on its machine; the result's `kill` says what the machine was asked. */
export function useCloseSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => sessionsApi.close(sessionId),
    onSuccess: (result) => afterArchiveChange(queryClient, result.session),
  });
}

export function useUnarchiveSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => sessionsApi.unarchive(sessionId),
    onSuccess: (updated: SessionSummary) => afterArchiveChange(queryClient, updated),
  });
}
