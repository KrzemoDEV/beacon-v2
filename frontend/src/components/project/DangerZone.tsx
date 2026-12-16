import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { api, type Project } from "../../api/client";
import { projectKey, projectSessionsKey, useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon } from "../icons";
import { Button, TextField } from "../ui";
import { ArchiveConfirm } from "./ArchiveConfirm";
import { OverviewSection } from "./OverviewSection";
import { refusalText } from "./refusal";

/**
 * Archive and delete. Archive opens its own confirmation (a destructive button in a popover or sheet);
 * Delete is confirmed by typing the slug: the button stays disabled until it matches. An archived
 * project has only Delete; Unarchive is in the header.
 */
export function DangerZone({ project }: { project: Project }) {
  const phone = useIsMobile();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const refresh = useRefreshProjects();
  const archived = project.archived_at !== null;
  const [typed, setTyped] = useState("");

  const remove = useMutation({
    mutationFn: () => api.deleteProject(project.slug),
    onSuccess: async () => {
      // Leave the page and drop the deleted project's queries before the refresh: otherwise they
      // refetch first and answer 404.
      await navigate("/projects");
      queryClient.removeQueries({ queryKey: projectKey(project.slug) });
      queryClient.removeQueries({ queryKey: projectSessionsKey(project.slug) });
      await refresh();
    },
  });
  const size = phone ? "lg" : "md";

  return (
    <OverviewSection tone="error" icon={<AlertIcon />} title="Danger zone" caption="Archive or delete this project" className="proj-danger" bleed>
      {!archived && (
        <div className="proj-danger-row">
          <p>
            <b>Archive</b> makes the ledger read-only and stops the project taking repositories. Nothing is deleted; you can
            unarchive.
          </p>
          <ArchiveConfirm
            slug={project.slug}
            name={project.name}
            trigger={(props) => (
              <Button {...props} size={size} block={phone}>
                Archive
              </Button>
            )}
          />
        </div>
      )}
      <form
        className="proj-danger-row"
        onSubmit={(event) => {
          event.preventDefault();
          if (typed === project.slug) remove.mutate();
        }}
      >
        <p id={`delete-${project.slug}`}>
          <b>Delete for good:</b> type <code>{project.slug}</code> to confirm. The ledger and its history go too.
        </p>
        <div className="proj-danger-confirm">
          <TextField
            label={`Type ${project.slug} to confirm`}
            hideLabel
            aria-describedby={`delete-${project.slug}`}
            value={typed}
            autoComplete="off"
            spellCheck={false}
            onChange={setTyped}
          />
          <Button type="submit" variant="destructive" size={size} loading={remove.isPending} disabled={typed !== project.slug}>
            Delete project
          </Button>
        </div>
      </form>
      {remove.error && (
        <p role="alert" className="proj-error">
          {refusalText(remove.error, {
            project_has_open_tasks:
              "This project still has unfinished tasks. Cancel or finish them on the board, then delete it.",
            project_busy: "The project is busy right now (another request is using it). Try again in a moment.",
          })}
        </p>
      )}
    </OverviewSection>
  );
}
