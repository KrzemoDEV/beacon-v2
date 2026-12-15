import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useIsMobile } from "../../../useIsMobile";
import { kbApi, type PromptPreview } from "../../../api/kb";
import { CopyText } from "../../../components/knowledge/CopyText";
import { PlayIcon } from "../../../components/sessions/icons";
import { Button, FullscreenModal, MarkdownEditor, TitleInput, formatCount } from "../../../components/ui";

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
 * and Done close it, and the opener gets the focus back. The form is the modal's body and the
 * result its side column (under the form on a phone). The passages and the prompt contain text from
 * the KB: they are shown as text, never as Markdown or links.
 */
export function PromptModal({ slug, name, onClose }: { slug: string; name: string; onClose: () => void }) {
  const phone = useIsMobile();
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
      subtitle={phone ? "Nothing is saved" : `What an agent would get for this task in ${name} · nothing is saved`}
      onCancel={onClose}
      cancelLabel="Done"
      shortcutHint="Ctrl / ⌘ + Enter builds"
      primary={{
        label: "Build prompt",
        icon: <PlayIcon />,
        onClick: () => build.mutate(),
        disabled: !ready,
        loading: build.isPending,
      }}
      aside={<PromptResult build={build} />}
    >
      <div className="pk-prompt">
        <TitleInput
          label="Title"
          value={title}
          maxLength={MAX_TITLE}
          hint="A task title, as you would write it on the board"
          onChange={setTitle}
        />
        <MarkdownEditor label="Brief" value={brief} maxLength={MAX_BRIEF} rows={6} onChange={setBrief} />
        <div className="pk-examples">
          <span className="pk-kicker">Start from</span>
          {EXAMPLES.map((example) => (
            <Button
              key={example.label}
              size="sm"
              onClick={() => {
                setTitle(example.title);
                setBrief(example.brief);
              }}
            >
              {example.label}
            </Button>
          ))}
        </div>
      </div>
    </FullscreenModal>
  );
}

/** The built prompt: how much of the budget it uses, the KB passages found and the text itself. */
function PromptResult({ build }: { build: { data?: PromptPreview; error: Error | null; isPending: boolean } }) {
  const result = build.data;
  if (build.error) {
    return (
      <p role="alert" className="pk-error">
        {build.error.message}
      </p>
    );
  }
  if (!result) {
    return (
      <p className="pk-note">
        Build the prompt to see the passages Beacon finds and the prompt as a session receives it. Nothing is
        assigned or stored.
      </p>
    );
  }
  const share = Math.min(1, result.prompt.length / Math.max(1, result.budget));
  return (
    <div className="pk-prompt-result">
      <section aria-label="Budget">
        <div className="pk-budget-head">
          <span className="pk-kicker">Budget</span>
          <span className="pk-mono">
            <b>{formatCount(result.prompt.length)}</b> of {formatCount(result.budget)} chars
          </span>
        </div>
        <div className="pk-meter" role="img" aria-label={`${Math.round(share * 100)}% of the budget used`}>
          <span style={{ width: `${share * 100}%` }} />
        </div>
      </section>
      <section aria-label="Passages found">
        <h3 className="pk-kicker">KB passages found · {result.passages.length}</h3>
        {result.passages.length === 0 ? (
          <p className="pk-note">
            No passage came back: nothing is embedded yet, the embedder did not answer in time, or no shared page
            is near this task. The delegate gets the brief alone.
          </p>
        ) : (
          <ol className="pk-passages">
            {result.passages.map((passage, index) => (
              <li key={index}>
                <code className="pk-passage-path">{passage.path}</code>
                <span className="pk-passage-text">{passage.text}</span>
              </li>
            ))}
          </ol>
        )}
      </section>
      <section aria-label="Prompt text">
        <div className="pk-budget-head">
          <h3 className="pk-kicker">The prompt an agent gets</h3>
          <CopyText text={result.prompt} label="Copy prompt" />
        </div>
        {/* A scrolling region must be reachable by keyboard. */}
        {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
        <pre className="pk-pre" aria-label="Prompt" tabIndex={0}>
          {result.prompt}
        </pre>
        <p className="pk-note">The fence names carry a random id in a real prompt.</p>
      </section>
    </div>
  );
}
