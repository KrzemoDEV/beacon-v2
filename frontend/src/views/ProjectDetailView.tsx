import { Suspense, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { ApiError, type Project } from "../api/client";
import { EditProjectModal } from "../components/project/EditProjectModal";
import { ProjectHeader } from "../components/project/ProjectHeader";
import { ProjectTabs, tabFromParam } from "../components/project/ProjectTabs";
import { PageError } from "../components/shell/PageError";
import { BackLink, Card, EmptyState, LinkButton, Skeleton } from "../components/ui";
import { useProject } from "../queries";
import { lazyPage } from "../lazyPage";
import { useIsMobile } from "../useIsMobile";
import { CurrentTab } from "./project/CurrentTab";
import { DigestPreview } from "./project/DigestPreview";
import { KbCard } from "./project/KbCard";
import { LedgerTab } from "./project/LedgerTab";
import { OverviewTab } from "./project/OverviewTab";
import { ReviewQueue } from "./project/ReviewQueue";

// The Knowledge tab (the memory list, search and chunk reader) is the project page's heaviest tab and
// the one opened least: a chunk of its own, loaded when the tab is first opened.
const KnowledgeTab = lazyPage(() => import("./project/KnowledgeTab").then((module) => module.KnowledgeTab));

/**
 * One project: its head card (the page's `h1`), seven tabs kept in the address (`?tab=ledger`) and the
 * open tab's panel. The route's handle says the page draws its own heading (routes.tsx), so the shell
 * shows only the kind of page.
 */
export function ProjectDetailView() {
  const { slug = "" } = useParams();
  const query = useProject(slug);
  const mobile = useIsMobile();
  const [params] = useSearchParams();
  // A Knowledge chunk opened on a phone is a full page of its own (it draws its own back link and
  // title): no project header, tabs or back link around it.
  const fullPage = mobile && tabFromParam(params.get("tab")) === "knowledge" && params.get("item") !== null;
  const back = fullPage ? null : <BackLink to="/projects">{mobile ? "Projects" : "All projects"}</BackLink>;

  if (query.error instanceof ApiError && query.error.status === 404) {
    return (
      <div className="proj-page">
        {back}
        <h1 className="visually-hidden">Project not found</h1>
        <Card>
          <EmptyState title={`No project “${slug}”`} actions={<LinkButton to="/projects">Open the projects</LinkButton>}>
            It may have been deleted, or the address is wrong. Pick one from the list.
          </EmptyState>
        </Card>
      </div>
    );
  }
  if (query.error && !query.data) {
    return (
      <div className="proj-page">
        {back}
        <h1 className="visually-hidden">Project</h1>
        <PageError title="Could not load the project" error={query.error} onRetry={() => void query.refetch()} />
      </div>
    );
  }
  if (!query.data) {
    return (
      <div className="proj-page">
        {back}
        <h1 className="visually-hidden">Project</h1>
        <Skeleton kind="card" count={3} label="Loading the project" announce />
      </div>
    );
  }
  return (
    <div className="proj-page" data-focus-home tabIndex={-1}>
      {back}
      {query.error && (
        <PageError title="Could not refresh the project" error={query.error} tone="waiting" onRetry={() => void query.refetch()}>
          What is shown may be old.
        </PageError>
      )}
      <ProjectDetail project={query.data} fullPage={fullPage} />
    </div>
  );
}

function ProjectDetail({ project, fullPage }: { project: Project; fullPage: boolean }) {
  const { slug } = project;
  const archived = project.archived_at !== null;
  const [params] = useSearchParams();
  const tab = tabFromParam(params.get("tab"));
  const [editing, setEditing] = useState(false);

  return (
    <>
      {fullPage && <h1 className="visually-hidden">{project.name}</h1>}
      {!fullPage && (
        <>
          <ProjectHeader project={project} onEdit={() => setEditing(true)} />
          <ProjectTabs current={tab} waiting={archived ? 0 : project.pending_proposals} />
        </>
      )}
      {tab === "overview" && <OverviewTab project={project} />}
      {tab === "ledger" && <LedgerTab slug={slug} archived={archived} />}
      {tab === "current" && <CurrentTab slug={slug} archived={archived} />}
      {tab === "review" && <ReviewQueue project={slug} />}
      {tab === "digest" && <DigestPreview slug={slug} />}
      {tab === "kb" && <KbCard slug={slug} />}
      {tab === "knowledge" && (
        <Suspense fallback={<Skeleton kind="card" count={3} label="Loading the knowledge tab" announce />}>
          <KnowledgeTab slug={slug} />
        </Suspense>
      )}
      {editing && <EditProjectModal project={project} onClose={() => setEditing(false)} />}
    </>
  );
}
