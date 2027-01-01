import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Project } from "../../api/client";
import { projectSegments, repoLine, sessionTotal } from "../../projects";
import { STATUS_LABEL, STATUS_ORDER } from "../../sessions";
import { ChevronRightIcon, FolderIcon } from "../icons";
import { IconChip, Lamp, StackedBar, StatusPill } from "../ui";

/** One count of a project: a kicker and a number that stands out when it is something to do. */
function Stat({ label, tone, children }: { label: string; tone?: "tasks" | "accent"; children: ReactNode }) {
  return (
    <div className="pj-stat" data-tone={tone}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * A project as one row of the list: who it is, how its sessions stand, three counts that line up
 * from row to row, and the way in. The whole row is the link (the project's name, stretched over
 * it); "Open" is only the hint. No yellow action: a project asks for nothing, its proposals do.
 */
export function ProjectRow({ project }: { project: Project }) {
  const total = sessionTotal(project);
  const repos = repoLine(project);
  const archived = project.archived_at !== null;
  const hasKb = project.kb_path !== null;

  return (
    <li className="pj-row" data-archived={archived || undefined}>
      <div className="pj-id">
        <IconChip tone="projects">
          <FolderIcon />
        </IconChip>
        <div className="pj-id-text">
          <h3 className="pj-name">
            <Link className="pj-link" to={`/projects/${encodeURIComponent(project.slug)}`}>
              {project.name}
            </Link>
          </h3>
          <span className="pj-slug">{project.slug}</span>
        </div>
        <div className="pj-pills">
          {archived && <StatusPill tone="idle" label="archived" />}
          {hasKb ? <StatusPill tone="done" label="KB linked" /> : <StatusPill tone="stale" label="No KB" />}
        </div>
        {repos && <p className="pj-repos">{repos}</p>}
      </div>

      <div className="pj-sessions">
        <p className="pj-kicker">
          Sessions <b>{total}</b>
        </p>
        <StackedBar label={`Sessions of ${project.slug}`} segments={projectSegments(project)} />
        {total === 0 ? (
          <p className="pj-none">No sessions yet</p>
        ) : (
          <ul className="pj-legend">
            {STATUS_ORDER.filter((status) => project.sessions_by_status[status] > 0).map((status) => (
              <li key={status}>
                <Lamp tone={status} />
                {STATUS_LABEL[status]} <b>{project.sessions_by_status[status]}</b>
              </li>
            ))}
          </ul>
        )}
      </div>

      <dl className="pj-stats">
        <Stat label="Open tasks" tone={project.open_tasks > 0 ? "tasks" : undefined}>
          {project.open_tasks}
        </Stat>
        <Stat label="Proposals" tone={project.pending_proposals > 0 ? "accent" : undefined}>
          {project.pending_proposals}
        </Stat>
        <Stat label="KB pages">
          {hasKb ? (
            project.kb_shared
          ) : (
            <>
              <span aria-hidden="true">–</span>
              <span className="visually-hidden">none, no knowledge base</span>
            </>
          )}
        </Stat>
      </dl>

      <span className="pj-open" aria-hidden="true">
        <ChevronRightIcon />
        Open
      </span>
    </li>
  );
}
