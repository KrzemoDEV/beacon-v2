import { useMutation } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, type Project } from "../../api/client";
import { useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon, XIcon } from "../icons";
import { BranchIcon } from "../sessions/icons";
import { Button, EmptyState, ResponsiveOverlay, SectionCount, TextField } from "../ui";
import { OverviewSection } from "./OverviewSection";
import { refusalText } from "./refusal";

/** Removing a repository takes its sessions out of the project, so it asks first (a sheet on a phone). */
function RemoveRepo({
  slug,
  name,
  repo,
  onRemoved,
}: {
  slug: string;
  name: string;
  repo: string;
  onRemoved: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const [open, setOpen] = useState(false);
  const remove = useMutation({
    mutationFn: () => api.removeRepo(slug, repo),
    onSuccess: async () => {
      setOpen(false);
      await refresh();
      onRemoved();
    },
  });
  return (
    <ResponsiveOverlay
      title={`Remove ${repo}?`}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) remove.reset();
      }}
      align="end"
      width={380}
      trigger={(props) =>
        phone ? (
          <Button {...props} variant="ghost" size="lg" iconOnly aria-label={`Remove ${repo}`} icon={<XIcon />} />
        ) : (
          <Button {...props} variant="ghost" size="sm" icon={<XIcon />} aria-label={`Remove ${repo}`}>
            Remove
          </Button>
        )
      }
      footer={
        <div className="proj-confirm-actions">
          <Button size={phone ? "lg" : "md"} onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button variant="destructive" size={phone ? "lg" : "md"} loading={remove.isPending} onClick={() => remove.mutate()}>
            Remove repository
          </Button>
        </div>
      }
    >
      {() => (
        <div className="proj-confirm">
          <p>
            Sessions in <code>{repo}</code> stop belonging to {name}. They stay in the history; add the repository again to
            bring them back.
          </p>
          {remove.error && (
            <p role="alert" className="proj-error">
              {refusalText(remove.error, { project_archived: "This project is archived and takes no repository changes." })}
            </p>
          )}
        </div>
      )}
    </ResponsiveOverlay>
  );
}

/**
 * The repositories whose sessions belong to the project: each with Remove (asked first), and a field
 * to add one by its remote. An archived project takes no repository changes, so it only lists them.
 */
export function ReposCard({ project }: { project: Project }) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const archived = project.archived_at !== null;
  const [remote, setRemote] = useState("");
  const field = useRef<HTMLInputElement>(null);

  const add = useMutation({
    mutationFn: () => api.addRepo(project.slug, remote.trim()),
    onSuccess: async () => {
      setRemote("");
      await refresh();
    },
  });

  return (
    <OverviewSection
      tone="projects"
      icon={<BranchIcon />}
      title="Repositories"
      caption="Sessions in these repos belong here"
      end={project.repos.length > 0 ? <SectionCount size="sm">{project.repos.length}</SectionCount> : undefined}
      className="proj-repos"
    >
      {project.repos.length === 0 ? (
        <EmptyState size="sm" title="No repositories yet">
          {archived ? "An archived project takes no repositories." : "Add the remote of one below: its sessions will belong here."}
        </EmptyState>
      ) : (
        <ul className="proj-repo-list" data-focus-home tabIndex={-1}>
          {project.repos.map((repo) => (
            <li key={repo} className="proj-repo">
              <span className="proj-repo-icon" aria-hidden="true">
                <BranchIcon />
              </span>
              <span className="proj-repo-name">{repo}</span>
              {!archived && <RemoveRepo slug={project.slug} name={project.name} repo={repo} onRemoved={() => field.current?.focus()} />}
            </li>
          ))}
        </ul>
      )}
      {!archived && (
        <form
          className="proj-repo-add"
          onSubmit={(event) => {
            event.preventDefault();
            if (remote.trim()) add.mutate();
          }}
        >
          <TextField
            ref={field}
            label="Repository remote"
            hideLabel
            placeholder="github.com/owner/repo"
            value={remote}
            spellCheck={false}
            autoComplete="off"
            onChange={setRemote}
          />
          <Button type="submit" size={phone ? "lg" : "md"} icon={<PlusIcon />} loading={add.isPending} aria-disabled={remote.trim() === "" || undefined}>
            Add<span className="visually-hidden"> repository</span>
          </Button>
        </form>
      )}
      {add.error && (
        <p role="alert" className="proj-error">
          {refusalText(add.error, {
            repo_taken: `${remote.trim()} already belongs to another project. Remove it there first.`,
            project_archived: "This project is archived and takes no repository changes.",
          })}
        </p>
      )}
    </OverviewSection>
  );
}
