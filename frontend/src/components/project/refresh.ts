import { useQueryClient } from "@tanstack/react-query";
import { useRefreshLedger } from "../../ledger";
import { projectsKey } from "../../queries";

/**
 * After a write to a project's ledger from the panel: every ledger query and the audit log (as
 * `useRefreshLedger`), and the projects, whose "N to review" counts the write may have changed.
 */
export function useRefreshProjectLedger() {
  const queryClient = useQueryClient();
  const refreshLedger = useRefreshLedger();
  return () => Promise.all([refreshLedger(), queryClient.invalidateQueries({ queryKey: projectsKey })]);
}
