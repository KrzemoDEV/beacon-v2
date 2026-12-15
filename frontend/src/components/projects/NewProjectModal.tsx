import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api, type ProjectCreate, type UnassignedRepo } from "../../api/client";
import { repoName, SLUG_PATTERN, slugify } from "../../projects";
import { useRefreshProjects } from "../../queries";
import { span } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon } from "../icons";
import { useDiscardConfirm } from "../project/DiscardSheet";
import { failureSentence } from "../shell/failure";
import {
  Callout,
  FullscreenModal,
  MarkdownEditor,
  Select,
  TextField,
  TitleInput,
} from "../ui";

const MAX_GUIDELINES = 20_000;
/** The server's range for a stale threshold is 60 s to 7 days; these are the useful steps. */
const STALE_STEPS = [300, 900, 1800, 3600, 7200, 21_600, 86_400];
const SLUG_RULE =
  "Lowercase letters, digits and dashes, starting with a letter or digit, at most 63 characters.";

/**
 * New project in a full-screen window: name, slug, KB path, review guidelines, the repositories
 * that join (picked from the unassigned ones) and the stale threshold; one request makes all of
 * it, so a refusal leaves nothing half-made. The slug follows the name until it is typed in.
 */
export function NewProjectModal({
  repos,
  defaultStaleAfter,
  onClose,
}: {
  /** The unassigned repositories a project can take along. */
  repos: readonly UnassignedRepo[];
  /** The server's threshold in seconds, named in the first choice of "Stale after". */
  defaultStaleAfter: number;
  onClose: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjects();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugTyped, setSlugTyped] = useState(false);
  const [kbPath, setKbPath] = useState("");
  const [guidelines, setGuidelines] = useState("");
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [staleAfter, setStaleAfter] = useState("");

  // Anything typed or picked would be lost by Esc, Cancel or Back.
  const dirty =
    name !== "" ||
    slugTyped ||
    kbPath !== "" ||
    guidelines !== "" ||
    picked.size > 0 ||
    staleAfter !== "";
  const { confirmDiscard, sheet } = useDiscardConfirm(
    "The new project is not created yet.",
  );

  const create = useMutation({
    mutationFn: (body: ProjectCreate) => api.createProject(body),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });

  const slugBad = slug !== "" && !SLUG_PATTERN.test(slug);
  const ready = name.trim() !== "" && SLUG_PATTERN.test(slug);

  function submit() {
    if (!ready || create.isPending) return;
    create.mutate({
      slug,
      name: name.trim(),
      // Left out when empty: "no KB path" and "no guidelines" are the defaults.
      ...(kbPath.trim() ? { kb_path: kbPath.trim() } : {}),
      ...(guidelines.trim() ? { review_guidelines: guidelines } : {}),
      repos: repos
        .filter((r) => picked.has(r.git_remote))
        .map((r) => r.git_remote),
      ...(staleAfter ? { stale_after_seconds: Number(staleAfter) } : {}),
    });
  }

  function togglePick(remote: string) {
    const next = new Set(picked);
    if (!next.delete(remote)) next.add(remote);
    setPicked(next);
  }

  return (
    <>
      <FullscreenModal
        open
        title="New project"
        shortcutHint="Ctrl / ⌘ + Enter creates"
        onCancel={onClose}
        dirty={dirty}
        confirmDiscard={confirmDiscard}
        primary={{
          label: "Create project",
          shortLabel: "Create",
          onClick: submit,
          disabled: !ready,
          loading: create.isPending,
        }}
        aside={
          <div className="pj-new-aside">
            <h3 className="pj-kicker">Repositories</h3>
            <p className="pj-new-note">
              Unassigned remotes sessions reported. Ticked ones join the
              project; their past sessions follow.
            </p>
            {repos.length === 0 ? (
              <p className="pj-new-note">
                None to pick: every remote seen so far belongs to a project.
              </p>
            ) : (
              <ul className="pj-picks">
                {repos.map((repo) => (
                  <li key={repo.git_remote}>
                    <label className="pj-pick">
                      <input
                        type="checkbox"
                        checked={picked.has(repo.git_remote)}
                        onChange={() => togglePick(repo.git_remote)}
                      />
                      <span className="pj-pick-name">
                        {repoName(repo.git_remote)}
                      </span>
                      <span className="pj-pick-remote">{repo.git_remote}</span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
            <h3 className="pj-kicker">Stale after</h3>
            <Select
              label="Stale after"
              title="Mark a silent session stale after"
              block
              value={staleAfter}
              onChange={setStaleAfter}
              options={[
                {
                  value: "",
                  label: `Server default (${span(defaultStaleAfter)})`,
                },
                ...STALE_STEPS.map((seconds) => ({
                  value: String(seconds),
                  label: span(seconds),
                })),
              ]}
            />
          </div>
        }
      >
        <form
          className="pj-new"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          {create.error && (
            <Callout
              tone="error"
              alert
              icon={<AlertIcon />}
              title="Could not create the project"
            >
              {failureSentence(create.error)}
            </Callout>
          )}
          <TitleInput
            label="Name"
            value={name}
            maxLength={200}
            required
            hint="The name people see. You can rename it later."
            onChange={(next) => {
              setName(next);
              if (!slugTyped) setSlug(slugify(next));
            }}
          />
          <div className="pj-new-pair">
            <TextField
              label="Slug"
              value={slug}
              maxLength={63}
              required
              autoComplete="off"
              spellCheck={false}
              hint="In URLs and the MCP tools; fixed once created"
              error={slugBad ? SLUG_RULE : undefined}
              onChange={(next) => {
                setSlugTyped(true);
                setSlug(next);
              }}
            />
            <TextField
              label="KB path"
              value={kbPath}
              maxLength={200}
              autoComplete="off"
              spellCheck={false}
              hint="Folder in the knowledge base; leave empty to link later"
              onChange={setKbPath}
            />
          </div>
          <MarkdownEditor
            label="Review guidelines"
            hint={
              phone
                ? "Optional"
                : "Optional · Markdown · empty uses Beacon's built-in ones"
            }
            foot={
              phone
                ? "Empty uses Beacon's built-in ones. Used when sessions review a change for this project"
                : "Used when sessions review a change for this project"
            }
            value={guidelines}
            maxLength={MAX_GUIDELINES}
            onChange={setGuidelines}
          />
        </form>
      </FullscreenModal>
      {sheet}
    </>
  );
}
