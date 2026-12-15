import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Project } from "../../api/client";
import { type PathCheck, kbApi } from "../../api/kb";
import type { components } from "../../api/schema";
import { useHealth, useRefreshProjects } from "../../queries";
import { DEFAULT_STALE_AFTER_S } from "../../systemStatus";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, SearchIcon, XIcon } from "../icons";
import { Button, Callout, FullscreenModal, MarkdownEditor, MarkdownHelp, Select, type SelectItem, TextField } from "../ui";
import { useDiscardConfirm } from "./DiscardSheet";
import { STALE_CHOICES, formatStale } from "./projectView";
import { refusalText } from "./refusal";

type Patch = components["schemas"]["ProjectPatch"];

/** What the KB said about a path: where it is, how many pages, whether decisions and an ADR template are there. */
function PathCheckResult({ check }: { check: PathCheck }) {
  if (!check.exists) {
    return (
      <p className="proj-check-result" data-ok="false" role="status">
        Nothing in the KB at <code>{check.path}</code>.
      </p>
    );
  }
  return (
    <p className="proj-check-result" data-ok="true" role="status">
      <CheckIcon />
      <span>
        <code>{check.path}</code>: {check.pages} pages{check.has_decisions ? ", has 30-Decisions/" : ", no 30-Decisions/ yet"}
        {check.template_path ? (
          <>
            , ADR template <code>{check.template_path}</code>
          </>
        ) : (
          ", built-in ADR template"
        )}
        .
      </span>
    </p>
  );
}

/**
 * Edit details: a full-screen form for the name, the KB path (with Check), the review guidelines and the
 * staleness threshold. Only what changed is sent. Clearing the KB path is staged like the rest and
 * saved with the form. Closing a changed form asks first.
 */
export function EditProjectModal({ project, onClose }: { project: Project; onClose: () => void }) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const serverDefault = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const [name, setName] = useState(project.name);
  const [kbPath, setKbPath] = useState(project.kb_path ?? "");
  const [guidelines, setGuidelines] = useState(project.review_guidelines ?? "");
  const [stale, setStale] = useState<number | null>(project.stale_after_seconds);

  const patch: Patch = {};
  if (name.trim() !== project.name) patch.name = name.trim();
  if (kbPath.trim() !== (project.kb_path ?? "")) patch.kb_path = kbPath.trim() || null;
  if (guidelines !== (project.review_guidelines ?? "")) patch.review_guidelines = guidelines.trim() ? guidelines : null;
  if (stale !== project.stale_after_seconds) patch.stale_after_seconds = stale;
  const changed = Object.keys(patch).length > 0;
  const { confirmDiscard, sheet } = useDiscardConfirm("The changes to this project's details are not saved yet.");

  const save = useMutation({
    mutationFn: () => api.updateProject(project.slug, patch),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });
  // "Check" asks the KB what is at the path before it is saved.
  const check = useMutation({ mutationFn: () => kbApi.validate(kbPath.trim(), project.slug) });

  const staleOptions: SelectItem[] = [
    { value: "default", label: `Beacon default (${formatStale(serverDefault)})` },
    ...[...new Set([...STALE_CHOICES, ...(project.stale_after_seconds ? [project.stale_after_seconds] : [])])]
      .sort((a, b) => a - b)
      .map((seconds) => ({ value: String(seconds), label: formatStale(seconds) })),
  ];
  const clearing = project.kb_path !== null && kbPath.trim() === "";

  const aside = (
    <>
      <section className="proj-aside-card" aria-labelledby="proj-edit-sessions">
        <h2 id="proj-edit-sessions" className="proj-aside-title">
          Sessions
        </h2>
        <Select
          label="Stale after"
          value={stale === null ? "default" : String(stale)}
          onChange={(value) => setStale(value === "default" ? null : Number(value))}
          options={staleOptions}
          block
        />
        <p className="proj-hint">A session silent this long counts as stale. Overrides the global setting for this project.</p>
      </section>
      <section className="proj-aside-card" aria-labelledby="proj-edit-kb">
        <h2 id="proj-edit-kb" className="proj-aside-title">
          KB link
        </h2>
        <p className="proj-hint">Unlinking keeps the pages; Beacon stops writing ADRs and digests.</p>
        <Button
          variant="ghost"
          size={phone ? "lg" : "md"}
          block
          icon={<XIcon />}
          aria-disabled={kbPath.trim() === "" || undefined}
          onClick={() => {
            setKbPath("");
            check.reset();
          }}
        >
          Clear KB path
        </Button>
      </section>
      <MarkdownHelp />
    </>
  );

  return (
    <>
      <FullscreenModal
        open
        title={`Edit ${project.name}`}
        subtitle={phone ? undefined : `${project.slug} · saved at once; reviews and the KB use it from the next run`}
        onCancel={onClose}
        dirty={changed}
        confirmDiscard={confirmDiscard}
        shortcutHint="Ctrl / ⌘ + Enter saves"
        primary={{
          label: "Save changes",
          shortLabel: "Save",
          icon: <CheckIcon />,
          disabled: name.trim() === "" || !changed,
          loading: save.isPending,
          onClick: () => (changed ? save.mutate() : onClose()),
        }}
        aside={aside}
      >
        <div className="proj-form">
          {save.error && (
            <Callout tone="error" alert title="The changes were not saved">
              {save.error.message}
            </Callout>
          )}
          <TextField label="Name" value={name} maxLength={200} required onChange={setName} />
          <div className="proj-field">
            <div className="proj-kb-row">
              <TextField
                label="KB path"
                value={kbPath}
                maxLength={200}
                onChange={(value) => {
                  setKbPath(value);
                  check.reset();
                }}
              />
              <Button
                size={phone ? "lg" : "md"}
                icon={<SearchIcon />}
                loading={check.isPending}
                aria-disabled={kbPath.trim() === "" || undefined}
                onClick={() => check.mutate()}
              >
                Check
              </Button>
            </div>
            {check.error && (
              <p role="alert" className="proj-error">
                {refusalText(check.error, { kb_off: "The KB link is off on this server, so a path cannot be checked." })}
              </p>
            )}
            {check.data && <PathCheckResult check={check.data} />}
            <p className="proj-hint">
              {clearing
                ? "The KB path is cleared when you save."
                : "Where the project's pages and ADRs live in the KB. Check asks the KB what is there before you save."}
            </p>
          </div>
          <MarkdownEditor
            label="Review guidelines"
            value={guidelines}
            onChange={setGuidelines}
            maxLength={20000}
            rows={phone ? 7 : 9}
            foot="What the review model checks a pull request against. Empty uses the built-in guidelines."
          />
        </div>
      </FullscreenModal>
      {sheet}
    </>
  );
}
