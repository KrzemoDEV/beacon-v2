import type { MachineSummary, Project } from "../../api/client";
import { machineCounts, offlineMachines } from "../../systemStatus";

/** What the More sheet says under "Machines": how many, and who is not reporting. */
export function machinesCaption(
  machines: MachineSummary[] | undefined,
  staleAfterSeconds: number,
  now: number,
): string {
  if (!machines) return "Who reports, and who has gone quiet";
  const { total } = machineCounts(machines, staleAfterSeconds, now);
  if (total === 0) return "None enrolled yet";
  const noun = `${total} ${total === 1 ? "machine" : "machines"}`;
  const [first, ...others] = offlineMachines(machines, staleAfterSeconds, now);
  if (!first) return `${noun} · all reporting`;
  const state = first.quietFor ? `offline ${first.quietFor}` : "has not reported yet";
  return `${noun} · ${first.name} ${state}${others.length > 0 ? ` +${others.length} more` : ""}`;
}

/** What the More sheet says under "Projects": the names of the ones in use. */
export function projectsCaption(projects: Project[] | undefined): string {
  if (!projects) return "Repositories, sessions and their ledgers";
  const names = projects.filter((p) => !p.archived_at).map((p) => p.name);
  return names.length > 0 ? names.join(", ") : "No projects yet";
}
