import { useEffect, useRef } from "react";
import type { Project, UnassignedRepo } from "../../api/client";
import { repoName } from "../../projects";
import { useUnassignedRepos } from "../../queries";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { readable } from "../sessions/SafeCopy";
import { Card, IconChip, SectionHeader, Skeleton } from "../ui";
import { PageError } from "../shell/PageError";
import { AddToProject } from "./AddToProject";
import { BranchIcon } from "./icons";

function RepoRow({
  repo,
  projects,
  onAdded,
}: {
  repo: UnassignedRepo;
  projects: readonly Project[];
  onAdded: () => void;
}) {
  const detail = [
    `${repo.event_count} ${repo.event_count === 1 ? "event" : "events"}`,
    <span key="seen">
      last seen <time dateTime={repo.last_seen_at}>{ago(repo.last_seen_at)}</time> ago
    </span>,
    // A directory a session reported: shown as text, control characters written out.
    repo.example_cwd ? readable(repo.example_cwd) : null,
  ].filter((part) => part !== null);
  return (
    <li className="pj-repo">
      <span className="pj-repo-icon">
        <IconChip tone="neutral" size="sm">
          <BranchIcon />
        </IconChip>
      </span>
      <div className="pj-repo-text">
        <p className="pj-repo-name">{repoName(repo.git_remote)}</p>
        <p className="pj-repo-detail">
          <span className="pj-repo-remote">{repo.git_remote}</span>
          {detail.map((part, i) => (
            <span key={i} className="pj-repo-part">
              {part}
            </span>
          ))}
        </p>
      </div>
      <div className="pj-repo-action">
        <AddToProject repo={repo} projects={projects} onAdded={onAdded} />
      </div>
    </li>
  );
}

/**
 * The repositories sessions reported that no project owns, each with "Add to project". Adding
 * one removes its row, and with it the button that was pressed: the focus then goes to the next
 * row's button, or to the section's title when that was the last.
 */
export function UnassignedRepos({ projects }: { projects: readonly Project[] }) {
  const phone = useIsMobile();
  const query = useUnassignedRepos();
  const repos = query.data;
  const root = useRef<HTMLElement>(null);
  const title = useRef<HTMLDivElement>(null);
  // Which row was added (and where it stood), until the list has been read again.
  const pending = useRef<{ remote: string; index: number } | null>(null);

  useEffect(() => {
    const wanted = pending.current;
    if (!wanted || !repos || repos.some((r) => r.git_remote === wanted.remote)) return;
    pending.current = null;
    const buttons = root.current?.querySelectorAll<HTMLElement>("[data-add-trigger]");
    (buttons?.[Math.min(wanted.index, (buttons?.length ?? 1) - 1)] ?? title.current)?.focus();
  }, [repos]);

  return (
    <Card as="section" flush className="pj-unassigned" aria-labelledby="pj-unassigned-title" ref={root}>
      <div ref={title} tabIndex={-1} className="pj-unassigned-head">
        <SectionHeader
          tone="neutral"
          size={phone ? "sm" : "md"}
          id="pj-unassigned-title"
          title="Unassigned repositories"
          caption={phone ? "No project owns these yet" : "Sessions reported these remotes but no project owns them yet"}
          icon={<BranchIcon />}
        />
      </div>
      {query.isPending ? (
        <Skeleton kind="row" count={2} label="Loading unassigned repositories" />
      ) : query.error ? (
        <div className="pj-pad">
          <PageError title="Could not load repositories" error={query.error} onRetry={() => void query.refetch()} />
        </div>
      ) : repos && repos.length === 0 ? (
        <p className="pj-note">None yet. They appear here when a session reports a git remote no project owns.</p>
      ) : (
        <ul className="pj-repos-list">
          {repos?.map((repo, index) => (
            <RepoRow
              key={repo.git_remote}
              repo={repo}
              projects={projects}
              onAdded={() => {
                pending.current = { remote: repo.git_remote, index };
              }}
            />
          ))}
        </ul>
      )}
    </Card>
  );
}
