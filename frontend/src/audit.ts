import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { AUDIT_PAGE, auditApi, type AuditFilter } from "./api/audit";
import { auditKey } from "./queries";

// Under ["audit"], which the writes that leave an audit row (a project change, a KB write)
// invalidate: one prefix refreshes the rows and the counts.
const auditListKey = (filter: AuditFilter) => [...auditKey, "list", filter] as const;
const auditCountsKey = (filter: AuditFilter) => [...auditKey, "counts", filter] as const;

/** The audit log under a filter, newest first, one page per "Load older". */
export function useAudit(filter: AuditFilter) {
  return useInfiniteQuery({
    queryKey: auditListKey(filter),
    // `pageParam` is the smallest id seen so far; undefined for the first page.
    queryFn: ({ pageParam }) => auditApi.list(filter, pageParam),
    initialPageParam: undefined as number | undefined,
    // A short page means there is nothing older.
    getNextPageParam: (last) => (last.length < AUDIT_PAGE ? undefined : last[last.length - 1].id),
  });
}

/** The totals for the same filter: the number of matching rows and the count behind each tab and chip. */
export function useAuditCounts(filter: AuditFilter) {
  return useQuery({
    queryKey: auditCountsKey(filter),
    queryFn: () => auditApi.counts(filter),
    // Picking a tab asks again: the old numbers stay on the tabs meanwhile instead of vanishing.
    placeholderData: keepPreviousData,
  });
}
