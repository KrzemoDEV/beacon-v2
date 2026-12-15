import { useMutation } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { Button, ResponsiveOverlay, type OverlayTriggerProps } from "../ui";
import { ArchiveIcon } from "./icons";
import { useRefreshProjectLedger } from "./refresh";

/**
 * Archive asks first, in a popover (a sheet on a phone): the ledger becomes read-only and the
 * project takes no repositories. Nothing is deleted and Unarchive undoes it, but agents stop writing,
 * so it is confirmed with a destructive button, never a yellow one. `trigger` is the control that
 * opens it (the danger zone's button, the ⋯ menu's item); `onDone` runs when the server has archived it.
 */
export function ArchiveConfirm({
  slug,
  name,
  trigger,
  onDone,
}: {
  slug: string;
  name: string;
  trigger: (props: OverlayTriggerProps) => ReactNode;
  onDone?: () => void;
}) {
  const size = useIsMobile() ? "lg" : "md";
  const refresh = useRefreshProjects();
  const refreshLedger = useRefreshProjectLedger();
  const [open, setOpen] = useState(false);

  const archive = useMutation({
    mutationFn: () => api.archiveProject(slug),
    onSuccess: async () => {
      // Close first, so the focus goes back to the button before the refresh takes it away. `onDone`
      // also runs before the refresh: the menu that holds the trigger is gone once the project reads as archived.
      setOpen(false);
      onDone?.();
      await Promise.all([refresh(), refreshLedger()]);
    },
  });

  return (
    <ResponsiveOverlay
      title={`Archive ${name}?`}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) archive.reset();
      }}
      align="end"
      width={400}
      trigger={trigger}
      footer={
        <div className="proj-confirm-actions">
          <Button size={size} onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button variant="destructive" size={size} icon={<ArchiveIcon />} loading={archive.isPending} onClick={() => archive.mutate()}>
            Archive project
          </Button>
        </div>
      }
    >
      {() => (
        <div className="proj-confirm">
          <p>
            The ledger becomes read-only and the project takes no new repositories. Agents can no longer
            write to it. Nothing is deleted; Unarchive lets agents write again.
          </p>
          {archive.error && (
            <p role="alert" className="proj-error">
              {archive.error.message}
            </p>
          )}
        </div>
      )}
    </ResponsiveOverlay>
  );
}
