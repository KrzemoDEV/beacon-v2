import { Link } from "react-router";
import type { Project } from "../../api/client";
import { useLedgerCounts, useLedgerCurrent } from "../../ledger";
import { ago } from "../../sessions";
import { ChevronRightIcon, ListIcon } from "../icons";
import { Skeleton } from "../ui";
import { OverviewSection } from "./OverviewSection";

function Tile({ value, label, accent = false }: { value: string; label: string; accent?: boolean }) {
  return (
    <div className="proj-tile" data-accent={accent || undefined}>
      <span className="proj-tile-value">{value}</span>
      <span className="proj-tile-label">{label}</span>
    </div>
  );
}

/**
 * The ledger at a glance (desktop Overview): proposals waiting, subjects in force, entries and when
 * the last was recorded, and a link to the tab. The counts are over the whole ledger.
 */
export function LedgerGlance({ project }: { project: Project }) {
  const counts = useLedgerCounts(project.slug);
  const current = useLedgerCurrent(project.slug);
  const inForce = current.data?.filter((item) => item.accepted).length;
  const waiting = project.pending_proposals;

  return (
    <OverviewSection tone="projects" icon={<ListIcon />} title="Ledger" caption="Decisions, findings and handoffs">
      {counts.isPending || current.isPending ? (
        <Skeleton kind="tile" count={3} label="Loading the ledger at a glance" className="proj-tiles" />
      ) : (
        <div className="proj-tiles">
          <Tile accent={waiting > 0} value={String(waiting)} label={waiting === 1 ? "proposal waiting" : "proposals waiting"} />
          <Tile value={inForce === undefined ? "–" : String(inForce)} label={inForce === 1 ? "subject in force" : "subjects in force"} />
          <Tile
            value={counts.data ? counts.data.total.toLocaleString("en") : "–"}
            label={
              counts.data?.last_recorded_at
                ? `${counts.data.total === 1 ? "entry" : "entries"}, last ${ago(counts.data.last_recorded_at)} ago`
                : counts.data?.total === 1
                  ? "entry"
                  : "entries"
            }
          />
        </div>
      )}
      <Link className="proj-more-link" to={{ search: "?tab=ledger" }}>
        Open ledger
        <ChevronRightIcon />
      </Link>
    </OverviewSection>
  );
}
