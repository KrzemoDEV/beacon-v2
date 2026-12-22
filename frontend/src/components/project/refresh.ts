import { useQueryClient } from "@tanstack/react-query";
import { adrRequestsKey } from "../../kb";
import { useRefreshLedger } from "../../ledger";
import { projectsKey } from "../../queries";

/**
 * After a write to a project's ledger from the panel: every ledger query and the audit log (as
 * `useRefreshLedger`), the projects, whose "N to review" counts the write may have changed, and
 * the ADR requests, which an acceptance adds to ("ADRs to write").
 */
export function useRefreshProjectLedger() {
  const queryClient = useQueryClient();
  const refreshLedger = useRefreshLedger();
  return () =>
    Promise.all([
      refreshLedger(),
      queryClient.invalidateQueries({ queryKey: projectsKey }),
      queryClient.invalidateQueries({ queryKey: adrRequestsKey }),
    ]);
}
