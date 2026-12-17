import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type Project } from "../../api/client";
import { useRefreshProjects } from "../../queries";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { ClockIcon, FolderIcon, PencilIcon, PulseIcon, RefreshIcon } from "../icons";
import { BranchIcon } from "../sessions/icons";
import { Button, DetailHeader, Menu, MenuItem, MetaItem, StatusPill, useMenuClose } from "../ui";
import { ArchiveConfirm } from "./ArchiveConfirm";
import { CopyMenuItem } from "./CopyMenuItem";
import { StartSessionDialog } from "./StartSessionDialog";
import { BookIcon } from "./icons";

/** "Archive…" in the ⋯ menu: opens its confirmation; the menu closes when the project is archived. */
function ArchiveItem({ project }: { project: Project }) {
  const closeMenu = useMenuClose();
  const [done, setDone] = useState(false);
  // Closed in an effect, after the confirmation has unmounted: a modal sheet would still hold the
  // page inert, the menu's button included, and the focus could not return to it.
  useEffect(() => {
    if (done) closeMenu();
  }, [done, closeMenu]);
  return (
    <ArchiveConfirm
      slug={project.slug}
      name={project.name}
      onDone={() => setDone(true)}
      trigger={(props) => (
        <MenuItem
          keepOpen
          destructive
          label="Archive…"
          aria-haspopup={props["aria-haspopup"]}
          aria-expanded={props["aria-expanded"]}
          aria-controls={props["aria-controls"]}
          onSelect={props.onClick}
        />
      )}
    />
  );
}

/**
 * The project's head card and the page's `h1`: its state (active or archived) with "N to review", the
 * name and slug, a meta line (slug, KB path, repositories, sessions, when it was created or archived)
 * and the actions. Edit opens the details form; an archived project has Unarchive instead. The ⋯ menu
 * has Copy slug and Archive. On a phone the actions are a full-width row under the card.
 */
export function ProjectHeader({ project, onEdit }: { project: Project; onEdit: () => void }) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const archived = project.archived_at !== null;
  const primary = useRef<HTMLButtonElement>(null);

  // Archiving swaps Edit for Unarchive (and back) under the person's focus: keep it on the button.
  const wasArchived = useRef(archived);
  useEffect(() => {
    if (wasArchived.current !== archived) primary.current?.focus();
    wasArchived.current = archived;
  }, [archived]);

  const unarchive = useMutation({ mutationFn: () => api.unarchiveProject(project.slug), onSuccess: refresh });

  const size = phone ? "lg" : "md";
  const action = archived ? (
    <Button ref={primary} size={size} block={phone} icon={<RefreshIcon />} loading={unarchive.isPending} onClick={() => unarchive.mutate()}>
      Unarchive
    </Button>
  ) : (
    <Button ref={primary} size={size} block={phone} icon={<PencilIcon />} onClick={onEdit}>
      {phone ? "Edit details" : "Edit"}
    </Button>
  );
  const start = archived ? null : (
    <StartSessionDialog
      slug={project.slug}
      trigger={(props) => (
        <Button size={size} block={phone} variant="secondary" {...props}>
          Start session
        </Button>
      )}
    />
  );
  const menu = (
    <Menu label="More actions for this project" size={phone ? "lg" : "md"}>
      <CopyMenuItem label="Copy slug" value={project.slug} />
      {!archived && <ArchiveItem project={project} />}
    </Menu>
  );
  const sessions = project.session_count;
  const working = project.sessions_by_status.working;

  return (
    <>
      <DetailHeader
        tone={archived ? "idle" : "working"}
        title={project.name}
        subtitle={project.slug}
        status={archived ? <StatusPill tone="stale" label="archived" /> : <StatusPill tone="working" label="active" />}
        flags={
          project.pending_proposals > 0 && !archived ? <StatusPill tone="accent" label={`${project.pending_proposals} to review`} /> : undefined
        }
        meta={
          <>
            <MetaItem icon={<FolderIcon />} mono>
              {project.slug}
            </MetaItem>
            {project.kb_path && (
              <MetaItem icon={<BookIcon />} mono>
                {project.kb_path}
              </MetaItem>
            )}
            <MetaItem icon={<BranchIcon />}>
              {project.repos.length} {project.repos.length === 1 ? "repository" : "repositories"}
            </MetaItem>
            <MetaItem icon={<PulseIcon />}>
              {sessions} {sessions === 1 ? "session" : "sessions"}
              {working > 0 && ` · ${working} working`}
            </MetaItem>
            <MetaItem icon={<ClockIcon />} mono>
              {archived && project.archived_at ? (
                <time dateTime={project.archived_at}>archived {ago(project.archived_at)} ago</time>
              ) : (
                <time dateTime={project.created_at}>created {ago(project.created_at)} ago</time>
              )}
            </MetaItem>
          </>
        }
        actionsBelow
        actions={
          <>
            {action}
            {start}
            {menu}
          </>
        }
      />
      {unarchive.error && (
        <p role="alert" className="proj-error">
          {unarchive.error.message}
        </p>
      )}
    </>
  );
}
