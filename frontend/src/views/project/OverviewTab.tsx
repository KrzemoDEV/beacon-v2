import type { Project } from "../../api/client";
import { LockIcon } from "../../components/icons";
import { DangerZone } from "../../components/project/DangerZone";
import { DetailsCard } from "../../components/project/DetailsCard";
import { LedgerGlance } from "../../components/project/LedgerGlance";
import { ProposalsCallout } from "../../components/project/ProposalsCallout";
import { RecentSessions } from "../../components/project/RecentSessions";
import { ReposCard } from "../../components/project/ReposCard";
import { Callout } from "../../components/ui";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";

/**
 * The project at a glance: what waits for you, the details as a read view, the repositories, the
 * ledger in numbers, the latest sessions and the danger zone. On a phone the sessions come first (what
 * is happening) and the ledger numbers are left to the Ledger tab.
 */
export function OverviewTab({ project }: { project: Project }) {
  const phone = useIsMobile();
  const archived = project.archived_at !== null;
  const callout = archived ? (
    <Callout tone="idle" icon={<LockIcon />} level={2} title={`Archived ${ago(project.archived_at ?? project.created_at)} ago`}>
      The ledger is read-only and the project takes no new repositories. Nothing has been deleted; Unarchive lets agents
      write again.
    </Callout>
  ) : project.pending_proposals > 0 ? (
    <ProposalsCallout project={project} />
  ) : null;

  if (phone) {
    return (
      <div className="proj-overview">
        {callout}
        <RecentSessions project={project} />
        <DetailsCard project={project} />
        <ReposCard project={project} />
        <DangerZone project={project} />
      </div>
    );
  }
  return (
    <div className="proj-overview">
      {callout}
      <div className="proj-ov-grid">
        <DetailsCard project={project} />
        <div className="proj-ov-side">
          <ReposCard project={project} />
          {!archived && <LedgerGlance project={project} />}
        </div>
      </div>
      <RecentSessions project={project} />
      <DangerZone project={project} />
    </div>
  );
}
