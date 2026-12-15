import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Project, type UnassignedRepo } from "../../api/client";
import { repoName } from "../../projects";
import { useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { ChevronDownIcon } from "../icons";
import { failureSentence } from "../shell/failure";
import { Button, ChoiceGroup, ChoiceRow, ResponsiveOverlay, SearchField } from "../ui";

/** How many projects the list shows before the search field is needed. */
const SHOWN = 4;

/**
 * "Add to project" on an unassigned repository: choose one of the active projects and confirm. The
 * choices are a Popover under the button on a desktop and a sheet on a phone. A refusal (the
 * repository belongs to another project meanwhile, the project was archived) stays in the overlay.
 */
export function AddToProject({
  repo,
  projects,
  onAdded,
}: {
  repo: UnassignedRepo;
  /** Only active projects can take a repository. */
  projects: readonly Project[];
  /** The repository was added; its row goes once the lists are read again. */
  onAdded: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const name = repoName(repo.git_remote);

  const add = useMutation({
    mutationFn: (slug: string) => api.addRepo(slug, repo.git_remote),
    onSuccess: async () => {
      // Told first: the row (and this button) goes when the lists are read again, so the list
      // has to know where the focus is to go next before that happens.
      onAdded();
      setOpen(false);
      await refresh();
    },
  });

  const wanted = query.trim().toLowerCase();
  const matches = projects.filter(
    (p) => wanted === "" || p.name.toLowerCase().includes(wanted) || p.slug.toLowerCase().includes(wanted),
  );
  const shown = wanted === "" ? matches.slice(0, SHOWN) : matches;
  const hidden = matches.length - shown.length;
  const target = projects.find((p) => p.slug === chosen);

  return (
    <ResponsiveOverlay
      title="Add to project"
      hint={`${name} · ${repo.event_count} ${repo.event_count === 1 ? "event" : "events"}`}
      width={380}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        // A choice, a search and a refusal belong to one opening.
        if (!next) {
          setChosen(null);
          setQuery("");
          add.reset();
        }
      }}
      trigger={(props) => (
        <Button
          {...props}
          data-add-trigger
          variant="secondary"
          size={phone ? "lg" : "sm"}
          block={phone}
          icon={<ChevronDownIcon />}
          aria-label={`Add to project: ${name}`}
        >
          Add to project
        </Button>
      )}
      footer={
        <div className="pj-add-actions">
          <Button variant="ghost" size={phone ? "lg" : "md"} onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size={phone ? "lg" : "md"}
            disabled={!target}
            loading={add.isPending}
            onClick={() => target && add.mutate(target.slug)}
          >
            {target ? `Add to ${target.name}` : "Add"}
          </Button>
        </div>
      }
    >
      {() => (
        <div className="pj-add">
          {projects.length === 0 ? (
            <p className="pj-add-note">No active project can take it. Create one first.</p>
          ) : (
            <>
              {projects.length > SHOWN && (
                <SearchField value={query} onChange={setQuery} label="Search projects" placeholder="Search projects" />
              )}
              <ChoiceGroup label="Project" value={chosen} onChange={setChosen}>
                {shown.map((p) => (
                  <ChoiceRow
                    key={p.project_id}
                    value={p.slug}
                    label={p.name}
                    description={`${p.slug} · ${p.repos.length} ${p.repos.length === 1 ? "repository" : "repositories"}`}
                  />
                ))}
              </ChoiceGroup>
              {matches.length === 0 && <p className="pj-add-note">Nothing matches “{query.trim()}”.</p>}
              {hidden > 0 && <p className="pj-add-note">{hidden} more · type to filter</p>}
            </>
          )}
          {add.error && (
            <p role="alert" className="pj-error">
              {failureSentence(add.error)}
            </p>
          )}
        </div>
      )}
    </ResponsiveOverlay>
  );
}
