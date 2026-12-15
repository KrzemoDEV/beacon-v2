import { useState } from "react";
import type { Complexity, SpecEdit, SpecOut } from "../../api/tasks";
import { COMPLEXITIES, complexityWord } from "../../taskSpecs";
import { useIsMobile } from "../../useIsMobile";
import { Button, SegmentedTabs, TextArea, TextField } from "../ui";

// The server's caps (specs/content.py): a section holds at most 20 entries of at most 1,000 characters.
const MAX_ITEMS = 20;
const MAX_ITEM_CHARS = 1000;
const MAX_REASON_CHARS = 500;

const lines = (items: readonly string[]) => items.join("\n");
const items = (text: string) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");

/** What is wrong with a section's text, or null: more entries or longer ones than the server takes. */
function listProblem(label: string, text: string): string | null {
  const entries = items(text);
  if (entries.length > MAX_ITEMS) return `${label}: at most ${MAX_ITEMS} lines`;
  if (entries.some((entry) => entry.length > MAX_ITEM_CHARS)) return `${label}: each line may have ${MAX_ITEM_CHARS} characters`;
  return null;
}

/**
 * The owner's edit of a finished spec, in place: the complexity and why, then the four lists, one
 * entry per line. What the model read (its sources) stays as it was. Save sends every field (the
 * server's PUT replaces them all); the tier follows the complexity on the server.
 */
export function SpecEditForm({
  spec,
  saving,
  error,
  onSave,
  onCancel,
}: {
  spec: SpecOut;
  saving: boolean;
  /** The server's refusal of the last save, as a sentence. */
  error: string | null;
  onSave: (edit: SpecEdit) => void;
  onCancel: () => void;
}) {
  const phone = useIsMobile();
  const [complexity, setComplexity] = useState<Complexity>(spec.complexity ?? "M");
  const [reason, setReason] = useState(spec.complexity_reason ?? "");
  const [approach, setApproach] = useState(lines(spec.approach));
  const [tests, setTests] = useState(lines(spec.tests));
  const [risks, setRisks] = useState(lines(spec.risks));
  const [questions, setQuestions] = useState(lines(spec.open_questions));

  const problem =
    listProblem("Approach", approach) ?? listProblem("Areas to cover with tests", tests) ?? listProblem("Risks", risks) ?? listProblem("Open questions", questions);

  return (
    <form
      className="tk-spec-edit"
      onSubmit={(event) => {
        event.preventDefault();
        if (problem || saving) return;
        onSave({
          complexity,
          complexity_reason: reason.trim(),
          approach: items(approach),
          tests: items(tests),
          risks: items(risks),
          open_questions: items(questions),
        });
      }}
    >
      <div className="tk-spec-edit-complexity">
        <SegmentedTabs
          label="Complexity"
          value={complexity}
          onChange={(value) => setComplexity(COMPLEXITIES.find((c) => c === value) ?? complexity)}
          items={COMPLEXITIES.map((c) => ({ value: c, label: `${c} · ${complexityWord(c)}` }))}
          fill={phone}
        />
        <TextField label="Why" value={reason} onChange={setReason} maxLength={MAX_REASON_CHARS} hint="One sentence: what makes it this size." />
      </div>
      <Lines label="Approach" hint="One step per line" value={approach} onChange={setApproach} />
      <Lines label="Areas to cover with tests" hint="One per line" value={tests} onChange={setTests} />
      <Lines label="Risks" hint="One per line" value={risks} onChange={setRisks} />
      <Lines label="Open questions" hint="One per line" value={questions} onChange={setQuestions} />
      {(problem || error) && (
        <p role="alert" className="tk-error">
          {problem ?? error}
        </p>
      )}
      <div className="tk-spec-edit-actions">
        <Button type="submit" variant="primary" size={phone ? "lg" : "md"} loading={saving} aria-disabled={problem !== null || undefined}>
          Save spec
        </Button>
        <Button variant="ghost" size={phone ? "lg" : "md"} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function Lines({ label, hint, value, onChange }: { label: string; hint: string; value: string; onChange: (value: string) => void }) {
  return <TextArea label={label} hint={hint} rows={4} value={value} onChange={onChange} />;
}
