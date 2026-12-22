import { useLedgerHealth } from "../../ledger";
import { useSessions } from "../../queries";
import { useSessionStats } from "../../sessionQueries";
import { openTaskCount, useTaskCounts } from "../../tasks";
import type { NavBadge } from "./NavItem";

/**
 * The counts beside the pages, keyed by path, and the number of sessions that need you (the page
 * header and the tab title show it too). What each counts:
 *  - Sessions: sessions that need you (waiting, error, or finished and not acknowledged), in the
 *    signal colour;
 *  - Tasks: tasks that are open (not done, cancelled or failed), neutral;
 *  - Review: ledger proposals waiting for a decision plus ADR requests waiting for a draft or a
 *    publish, in the signal colour.
 * A page with nothing to count has no badge. These read the same queries as the pages, so there
 * is no second request.
 */
export function useNavBadges(): { badges: Partial<Record<string, NavBadge>>; alerting: number } {
  // The server's count (the KPI "Needs you" reads it too): the list is capped at the newest
  // sessions, so counting it undercounts a large fleet. Its own count stands in until the first
  // answer.
  const listed = useSessions().data?.filter((s) => s.alerting).length ?? 0;
  const alerting = useSessionStats().data?.alerting ?? listed;
  const counts = useTaskCounts().data;
  const open = counts ? openTaskCount(counts.by_status) : 0;
  const health = useLedgerHealth().data;
  const pending = (health?.pending_reviews ?? 0) + (health?.adrs_awaiting ?? 0);

  const badges: Partial<Record<string, NavBadge>> = {};
  if (alerting > 0) badges["/sessions"] = { count: alerting, label: "need you", accent: true };
  if (open > 0) badges["/tasks"] = { count: open, label: "open", accent: false };
  if (pending > 0) badges["/review"] = { count: pending, label: "proposals and ADRs waiting for you", accent: true };
  return { badges, alerting };
}
