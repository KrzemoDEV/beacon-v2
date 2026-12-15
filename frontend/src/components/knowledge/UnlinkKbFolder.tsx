import { useMutation } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useRefreshKb } from "../../kb";
import { useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { Button, ResponsiveOverlay } from "../ui";
import { UnlinkIcon } from "./icons";
import { kbRefusal } from "./useKbActions";

/**
 * "Unlink folder…" on the connection card. Unlinking changes what every agent of the project is
 * given and what Beacon writes, so it is confirmed in a Popover (a sheet on a phone) with a
 * destructive button that says what stops. Linking the same folder again restores it; nothing
 * already in the KB is touched. The card is gone when it succeeds, so `onUnlinked` says where the
 * focus goes.
 */
export function UnlinkKbFolder({
  slug,
  path,
  onUnlinked,
}: {
  slug: string;
  path: string;
  onUnlinked: () => void;
}) {
  const phone = useIsMobile();
  const refreshProjects = useRefreshProjects();
  const refreshKb = useRefreshKb();
  const unlink = useMutation({
    mutationFn: () => api.updateProject(slug, { kb_path: null }),
    onSuccess: async () => {
      await Promise.all([refreshProjects(), refreshKb()]);
      onUnlinked();
    },
  });
  const size = phone ? "lg" : "sm";
  return (
    <ResponsiveOverlay
      title="Unlink the KB folder?"
      width={380}
      onOpenChange={(open) => {
        if (!open) unlink.reset();
      }}
      trigger={(props) => (
        <Button {...props} variant="ghost" size={size} icon={<UnlinkIcon />}>
          Unlink folder…
        </Button>
      )}
    >
      {({ close }) => (
        <div className="pk-unlink">
          <p className="pk-resolve-text">
            Agents of this project stop getting the ADRs and canonical pages under{" "}
            <code className="pk-path-inline">{path}</code>, and Beacon stops writing its digest and daily
            notes there. Pages already in the KB stay where they are; linking the folder again restores it.
          </p>
          {unlink.error && (
            <p role="alert" className="pk-error">
              {kbRefusal(unlink.error)}
            </p>
          )}
          <div className="pk-unlink-actions">
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              icon={<UnlinkIcon />}
              loading={unlink.isPending}
              onClick={() => unlink.mutate()}
            >
              Unlink folder
            </Button>
            <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}
