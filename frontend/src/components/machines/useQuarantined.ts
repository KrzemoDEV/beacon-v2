import { liveQuarantine, useQuarantines } from "../../ledger";

/** Whether a machine's ledger entries are quarantined now (the ⋯ menu's item changes with it). */
export function useQuarantined(machineId: string): boolean {
  return liveQuarantine(useQuarantines().data, "machine", machineId) !== undefined;
}
