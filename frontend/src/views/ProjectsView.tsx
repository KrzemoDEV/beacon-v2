import { useState } from "react";
import { ArchivedProjects } from "../components/projects/ArchivedProjects";
import { ProjectKpis } from "../components/projects/ProjectKpis";
import { ProjectRow } from "../components/projects/ProjectRow";
import { NewProjectModal } from "../components/projects/NewProjectModal";
import { UnassignedRepos } from "../components/projects/UnassignedRepos";
import { FolderIcon, PlusIcon } from "../components/icons";
import { useUrlChoice } from "../components/sessions/useUrlChoice";
import { PageError } from "../components/shell/PageError";
import { TopbarActions } from "../components/TopbarActions";
import { Button, EmptyState, SectionHeader, SegmentedTabs, Skeleton } from "../components/ui";
import { filterCounts, matchesFilter, PROJECT_FILTERS, sortProjects, summarize } from "../projects";
import { useHealth, useProjects, useUnassignedRepos } from "../queries";
import { DEFAULT_STALE_AFTER_S } from "../systemStatus";
import { useIsMobile } from "../useIsMobile";

/** Projects: every project as a row with its sessions, tasks and proposals, and the repositories nobody owns yet. */
export function ProjectsView() {
  const phone = useIsMobile();
  const query = useProjects();
  const unassigned = useUnassignedRepos();
  const staleAfter = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const [chosenFilter, setFilter] = useUrlChoice("show", PROJECT_FILTERS, "all");
  // A phone has no filter tabs (the accepted design), so a link with `?show=` must not hide rows there.
  const filter = phone ? "all" : chosenFilter;
  const [creating, setCreating] = useState(false);

  const projects = query.data;
  const live = sortProjects((projects ?? []).filter((p) => !p.archived_at));
  const archived = sortProjects((projects ?? []).filter((p) => p.archived_at));
  const shown = live.filter((p) => matchesFilter(p, filter));
  const counts = filterCounts(live);
  const summary = summarize(projects ?? []);
  const nothingYet = projects !== undefined && projects.length === 0;

  // With no project the empty state carries the page's one yellow action instead of the header.
  const newButton = (
    <Button variant="primary" size={phone ? "lg" : "md"} icon={<PlusIcon />} onClick={() => setCreating(true)}>
      New project
    </Button>
  );

  return (
    <section className="pj-page">
      {!nothingYet && <TopbarActions>{newButton}</TopbarActions>}

      {query.error && (
        <PageError title="Could not load projects" error={query.error} onRetry={() => void query.refetch()}>
          {projects ? "The list below is from the last time it loaded." : undefined}
        </PageError>
      )}

      {query.isPending && (
        <>
          {!phone && <Skeleton kind="tile" count={4} label="Loading project totals" className="pj-kpis" />}
          <Skeleton kind={phone ? "card" : "row"} count={4} label="Loading projects" announce />
        </>
      )}

      {nothingYet && (
        <div className="pj-empty">
          <EmptyState tone="projects" icon={<FolderIcon />} title="No projects yet" actions={newButton}>
            A project groups repositories, so their sessions, tasks and ledger live together. Create one, then
            add the repositories your sessions report.
          </EmptyState>
        </div>
      )}

      {projects && projects.length > 0 && (
        <>
          {!phone && (
            <ProjectKpis summary={summary} unassigned={unassigned.data?.length ?? null} now={Date.now()} />
          )}

          <section className="pj-list-section" aria-label="Active projects">
            {phone ? (
              <SectionHeader
                size="sm"
                tone="projects"
                icon={<FolderIcon />}
                title="Active"
                caption={`${summary.active} ${summary.active === 1 ? "project" : "projects"} · ${summary.proposals} ${summary.proposals === 1 ? "proposal" : "proposals"} waiting`}
              />
            ) : (
              <div className="pj-toolbar">
                <SegmentedTabs
                  label="Show projects"
                  value={filter}
                  onChange={(value) => setFilter(PROJECT_FILTERS.find((f) => f === value) ?? "all")}
                  items={[
                    { value: "all", label: "All", count: counts.all },
                    { value: "waiting", label: "Waiting on you", count: counts.waiting, tone: "accent" },
                    { value: "nokb", label: "No KB", count: counts.nokb },
                  ]}
                />
                <p className="pj-sorted">sorted by what needs you, then name</p>
              </div>
            )}

            {live.length === 0 ? (
              <EmptyState tone="projects" size="sm" icon={<FolderIcon />} title="No active projects">
                Every project is archived. Create a new one to start again.
              </EmptyState>
            ) : shown.length === 0 ? (
              <EmptyState
                tone="projects"
                size="sm"
                live
                icon={<FolderIcon />}
                title="No project matches"
                actions={
                  <Button variant="secondary" size="sm" onClick={() => setFilter("all")}>
                    Show all projects
                  </Button>
                }
              >
                None of the active projects is {filter === "waiting" ? "waiting on you" : "without a KB"}.
              </EmptyState>
            ) : (
              <ul className="pj-list">
                {shown.map((project) => (
                  <ProjectRow key={project.project_id} project={project} />
                ))}
              </ul>
            )}
          </section>

          <ArchivedProjects projects={archived} />
        </>
      )}

      {/* Without the projects there is nobody to give a repository to. */}
      {projects && <UnassignedRepos projects={live} />}

      {creating && (
        <NewProjectModal
          repos={unassigned.data ?? []}
          defaultStaleAfter={staleAfter}
          onClose={() => setCreating(false)}
        />
      )}
    </section>
  );
}
