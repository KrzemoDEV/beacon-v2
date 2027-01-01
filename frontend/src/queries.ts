import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api/client";

// Query keys name the cached data. TanStack Query stores each result under its
// key, so every component that asks for ["sessions"] shares one copy, and
// `setQueryData(["sessions"], ...)` or `invalidateQueries(...)` reach all of them.
export const sessionsKey = ["sessions"] as const;
export const machinesKey = ["machines"] as const;
// Under `machinesKey`, so the stream's `agent` frame (sent for every step of an action) re-reads it too.
export const agentActionsKey = (machineId: string) => [...machinesKey, machineId, "actions"] as const;
export const healthKey = ["health"] as const;

// The stream only reports changes. Staleness changes with nothing happening
// (a machine just goes quiet), so the list is also re-read on this interval.
const REFRESH_MS = 30_000;

export function useSessions() {
  return useQuery({
    queryKey: sessionsKey,
    queryFn: api.sessions,
    refetchInterval: REFRESH_MS,
  });
}

export function useMachines() {
  // A machine's last_seen_at moves with no frame on the stream, so the
  // sidebar's "machines reporting" count is kept current by polling too.
  return useQuery({ queryKey: machinesKey, queryFn: api.machines, refetchInterval: REFRESH_MS });
}

/** A machine's recent agent actions, newest first. */
export function useAgentActions(machineId: string) {
  return useQuery({ queryKey: agentActionsKey(machineId), queryFn: () => api.agentActions(machineId) });
}

/** Database, worker heartbeat and version: the sidebar's system status. */
export function useHealth() {
  // Nothing on the stream announces the worker's heartbeat, so it is polled.
  return useQuery({ queryKey: healthKey, queryFn: api.health, refetchInterval: REFRESH_MS });
}

// Keys are hierarchical: invalidating ["projects"] also refreshes every
// ["projects", slug], and invalidating ["sessions"] also reaches the
// per-project lists ["sessions", "project", slug].
export const projectsKey = ["projects"] as const;
export const projectKey = (slug: string) => ["projects", slug] as const;
export const unassignedKey = ["repos", "unassigned"] as const;
export const projectSessionsRootKey = ["sessions", "project"] as const;
export const projectSessionsKey = (slug: string) => [...projectSessionsRootKey, slug] as const;
export const auditKey = ["audit"] as const;

export function useProjects() {
  return useQuery({ queryKey: projectsKey, queryFn: api.projects });
}

export function useUnassignedRepos() {
  return useQuery({ queryKey: unassignedKey, queryFn: api.unassignedRepos });
}

export function useProject(slug: string) {
  return useQuery({
    queryKey: projectKey(slug),
    queryFn: () => api.project(slug),
  });
}

export function useProjectSessions(slug: string) {
  return useQuery({
    queryKey: projectSessionsKey(slug),
    queryFn: () => api.projectSessions(slug),
    refetchInterval: REFRESH_MS,
  });
}

/** After anything that moves sessions between projects or changes a project. */
export function useRefreshProjects() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: projectsKey }),
      queryClient.invalidateQueries({ queryKey: unassignedKey }),
      queryClient.invalidateQueries({ queryKey: sessionsKey }),
      queryClient.invalidateQueries({ queryKey: auditKey }),
    ]);
}
