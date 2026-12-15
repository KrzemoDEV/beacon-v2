import { useMutation, type UseMutationResult } from "@tanstack/react-query";
import { useState } from "react";
import { kbApi, type PromptPreview } from "../../../api/kb";
import { FullscreenModal } from "../../../components/ui";

// The server's bounds for a task (backend/src/beacon/board/service.py).
const MAX_TITLE = 200;
const MAX_BRIEF = 6000;

// Starting points for the preview: the small tasks that get delegated.
const EXAMPLES = [
  {
    label: "Unit tests",
    title: "Write unit tests for the importer",
    brief: "Cover the importer with pytest fixtures: the happy path and a malformed input.",
  },
  {
    label: "Refactor",
    title: "Refactor the retry helper",
    brief:
      "Split the retry helper into smaller functions. Keep the behaviour and the public names.",
  },
  {
    label: "Review",
    title: "Review this change",
    brief: "Review the diff for naming, error handling and tests against our conventions.",
  },
] as const;

/**
 * What a delegate would be given for a task, in a full-screen modal (the accepted design for the
 * prompt preview). Build prompt is the modal's one primary action, also Ctrl/⌘+Enter; Esc, the X
 * and Done close it, and the opener gets the focus back. The form's text and the result live here,
 * above the form, because the primary button is in the modal's bar.
 */
export function PromptModal({ slug, onClose }: { slug: string; onClose: () => void }) {
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const build = useMutation({
    mutationFn: () => kbApi.previewPrompt(slug, title.trim(), brief.trim()),
  });
  const ready = title.trim() !== "" && brief.trim() !== "";

  return (
    <FullscreenModal
      open
      title="Prompt preview"
      onCancel={onClose}
      cancelLabel="Done"
      shortcutHint="Ctrl / ⌘ + Enter builds"
      primary={{
        label: "Build prompt",
        onClick: () => build.mutate(),
        disabled: !ready,
        loading: build.isPending,
      }}
    >
      <PromptForm
        title={title}
        brief={brief}
        onTitle={setTitle}
        onBrief={setBrief}
        build={build}
        onSubmit={() => ready && !build.isPending && build.mutate()}
      />
    </FullscreenModal>
  );
}

function PromptForm({
  title,
  brief,
  onTitle,
  onBrief,
  build,
  onSubmit,
}: {
  title: string;
  brief: string;
  onTitle: (value: string) => void;
  onBrief: (value: string) => void;
  build: UseMutationResult<PromptPreview, Error, void>;
  onSubmit: () => void;
}) {
  const result = build.data;

  return (
    <form
      className="kn-prompt"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <p className="hint">
        What a delegate would be given for a task with this title and brief: the passages Beacon
        finds, inside the prompt as a session receives it. Nothing is assigned or stored.
      </p>
      <div className="row-form">
        <span className="meta">Start from</span>
        {EXAMPLES.map((example) => (
          <button
            key={example.label}
            type="button"
            onClick={() => {
              onTitle(example.title);
              onBrief(example.brief);
            }}
          >
            {example.label}
          </button>
        ))}
      </div>
      <label>
        Title
        <input value={title} maxLength={MAX_TITLE} onChange={(e) => onTitle(e.target.value)} />
      </label>
      <label>
        Brief
        <textarea
          rows={5}
          value={brief}
          maxLength={MAX_BRIEF}
          onChange={(e) => onBrief(e.target.value)}
        />
      </label>
      {build.error && <p role="alert">{build.error.message}</p>}
      {result && (
        <>
          <h3 className="kicker">Passages found ({result.passages.length})</h3>
          {result.passages.length === 0 ? (
            <p className="empty">
              No passage came back: nothing is embedded yet, the embedder did not answer in time, or
              no shared page is near this task. The delegate gets the brief alone.
            </p>
          ) : (
            <ol className="chunks">
              {result.passages.map((passage, index) => (
                <li key={index}>
                  <span className="meta mono">{passage.path}</span>
                  <pre className="text mono">{passage.text}</pre>
                </li>
              ))}
            </ol>
          )}
          <h3 className="kicker">Prompt</h3>
          <p className="hint">
            {result.prompt.length} of {result.budget} characters. The fence names carry a random id
            in a real prompt.
          </p>
          <pre className="text mono digest" aria-label="Prompt">
            {result.prompt}
          </pre>
        </>
      )}
    </form>
  );
}
