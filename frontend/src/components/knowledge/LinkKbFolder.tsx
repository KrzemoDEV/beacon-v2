import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../../api/client";
import { type PathCheck, kbApi } from "../../api/kb";
import { useRefreshKb } from "../../kb";
import { useRefreshProjects } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { Button, ResponsiveOverlay, TextField } from "../ui";
import { LinkIcon } from "./icons";
import { kbRefusal } from "./useKbActions";

/** What the KB holds at a path, in words: the Check result under the field. */
export function checkSentence(check: PathCheck): string {
  if (!check.exists) return `The KB has no pages under ${check.path} yet: create the folder there first.`;
  const parts = [`${check.pages} ${check.pages === 1 ? "page" : "pages"} under ${check.path}`];
  parts.push(check.has_decisions ? "has an ADR folder" : "no ADR folder yet");
  if (check.overlaps.length > 0) parts.push(`overlaps ${check.overlaps.join(", ")}`);
  return parts.join(" · ");
}

/**
 * "Link a KB folder": the yellow action of a project with no KB path. A popover (a sheet on a
 * phone) asks for the folder, Check reads what the KB holds there, Link saves it as the project's
 * KB path. The server refuses a folder with no pages or one another project already covers; its
 * sentence is shown in place. When the link is made the button is gone, so `onLinked` tells the
 * page where the focus goes.
 */
export function LinkKbFolder({ slug, onLinked }: { slug: string; onLinked: () => void }) {
  const phone = useIsMobile();
  const [path, setPath] = useState(`projects/${slug}`);
  const refreshProjects = useRefreshProjects();
  const refreshKb = useRefreshKb();
  const check = useMutation({ mutationFn: () => kbApi.validate(path.trim(), slug) });
  const link = useMutation({
    mutationFn: () => api.updateProject(slug, { kb_path: path.trim() }),
    onSuccess: async () => {
      await Promise.all([refreshProjects(), refreshKb()]);
      onLinked();
    },
  });
  const size = phone ? "lg" : "md";
  const empty = path.trim() === "";
  const note = check.error
    ? kbRefusal(check.error)
    : check.data
      ? checkSentence(check.data)
      : "Folder in the knowledge base, e.g. projects/docs-site";

  return (
    <ResponsiveOverlay
      title="Link a KB folder"
      hint="Esc closes"
      width={420}
      onOpenChange={(open) => {
        if (!open) {
          check.reset();
          link.reset();
        }
      }}
      trigger={(props) => (
        <Button {...props} variant="primary" size={size} icon={<LinkIcon />}>
          Link a KB folder
        </Button>
      )}
    >
      {({ close }) => (
        <form
          className="pk-link"
          onSubmit={(event) => {
            event.preventDefault();
            if (!empty && !link.isPending) link.mutate();
          }}
        >
          <TextField
            label="KB path"
            value={path}
            maxLength={200}
            data-autofocus
            hint={note}
            error={check.error ? note : undefined}
            onChange={(value) => {
              setPath(value);
              check.reset();
              link.reset();
            }}
          />
          {link.error && (
            <p role="alert" className="pk-error">
              {kbRefusal(link.error)}
            </p>
          )}
          <div className="pk-link-actions">
            <Button size={size} disabled={empty} loading={check.isPending} onClick={() => check.mutate()}>
              Check
            </Button>
            <span className="pk-spacer" />
            <Button variant="ghost" size={size} onClick={close}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" size={size} disabled={empty} loading={link.isPending}>
              Link folder
            </Button>
          </div>
        </form>
      )}
    </ResponsiveOverlay>
  );
}
