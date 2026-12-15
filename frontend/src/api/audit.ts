import { request } from "./client";
import type { components, operations } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type AuditRow = components["schemas"]["AuditRow"];
export type AuditCounts = components["schemas"]["AuditCounts"];

// The stored words of the two filters. The schema lists them on the query parameters only, so
// they are read from there: a new kind in the backend is a new member of the union (and a
// compile error in `GROUP_OF`, components/audit/actorKinds.ts, until it is given a chip).
type AuditQuery = NonNullable<operations["list_audit_api_audit_get"]["parameters"]["query"]>;
export type ActorKind = NonNullable<AuditQuery["actor_kind"]>[number];
export type AuditOutcome = NonNullable<AuditQuery["outcome"]>[number];

/** Rows per page; "Load older" asks for the next one. */
export const AUDIT_PAGE = 50;

/** What the server filters on: values of one filter are OR-ed, the two filters AND-ed. Empty = any. */
export type AuditFilter = {
  outcomes: readonly AuditOutcome[];
  kinds: readonly ActorKind[];
};

function filterParams(filter: AuditFilter): URLSearchParams {
  const query = new URLSearchParams();
  for (const outcome of filter.outcomes) query.append("outcome", outcome);
  for (const kind of filter.kinds) query.append("actor_kind", kind);
  return query;
}

export const auditApi = {
  // `beforeId` is the smallest id seen so far: ids only grow, so pages never overlap.
  list: (filter: AuditFilter, beforeId?: number) => {
    const query = new URLSearchParams({ limit: String(AUDIT_PAGE) });
    for (const [key, value] of filterParams(filter)) query.append(key, value);
    if (beforeId) query.set("before_id", String(beforeId));
    return request<AuditRow[]>(`/api/audit?${query}`);
  },
  // The true totals behind the tabs and chips, under the same filter.
  counts: (filter: AuditFilter) => {
    const query = filterParams(filter).toString();
    return request<AuditCounts>(`/api/audit/counts${query ? `?${query}` : ""}`);
  },
};
