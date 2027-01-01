import { waitLabel, type ProjectsSummary } from "../../projects";
import { STATUS_LABEL } from "../../sessions";
import { CheckSquareIcon, FolderIcon, PulseIcon } from "../icons";
import { KpiTile, Lamp } from "../ui";
import { BranchIcon } from "./icons";

/** The four headline numbers of the Projects page (desktop; a phone goes straight to the list). */
export function ProjectKpis({
  summary,
  unassigned,
  now,
}: {
  summary: ProjectsSummary;
  /** How many repositories no project owns; null while that list loads. */
  unassigned: number | null;
  now: number;
}) {
  const counts = (["working", "ready", "waiting", "error"] as const).filter((status) => summary[status] > 0);
  const names = summary.withProposals.slice(0, 3).join(", ");
  const more = summary.withProposals.length - 3;
  return (
    <div className="pj-kpis">
      <KpiTile
        tone="projects"
        label="Projects"
        value={summary.active}
        unit="active"
        icon={<FolderIcon />}
        meta={summary.archived > 0 ? `+${summary.archived} archived` : "none archived"}
      />
      <KpiTile
        tone="sessions"
        label="Sessions"
        value={summary.sessions}
        icon={<PulseIcon />}
        meta={
          counts.length > 0 ? (
            <ul className="pj-kpi-legend">
              {counts.map((status) => (
                <li key={status}>
                  <Lamp tone={status} />
                  {STATUS_LABEL[status]} <b>{summary[status]}</b>
                </li>
              ))}
            </ul>
          ) : summary.sessions === 0 ? (
            "no sessions yet"
          ) : (
            "none working, waiting for you or in error"
          )
        }
      />
      <KpiTile
        tone="accent"
        label="Proposals waiting"
        value={summary.proposals}
        icon={<CheckSquareIcon />}
        meta={
          summary.proposals === 0 || summary.oldestPending === null
            ? "nothing waits for you"
            : `oldest ${waitLabel(Math.max(0, Math.round((now - Date.parse(summary.oldestPending)) / 1000)))} · ${names}${more > 0 ? ` +${more}` : ""}`
        }
      />
      <KpiTile
        tone="neutral"
        label="Unassigned repos"
        value={unassigned ?? "–"}
        icon={<BranchIcon />}
        meta="sessions report them, no project owns them"
      />
    </div>
  );
}
