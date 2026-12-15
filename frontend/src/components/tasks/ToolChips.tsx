import { useState } from "react";
import { toolProblem } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon, XIcon } from "../icons";
import { Button, TextField } from "../ui";

/**
 * The tools a session may use without asking while it holds the task: exact names as removable
 * chips and "Add tool", which opens a small field. `*` and patterns are refused here as well as on
 * the server (it checks again).
 */
export function ToolChips({ tools, onChange }: { tools: readonly string[]; onChange: (tools: string[]) => void }) {
  const phone = useIsMobile();
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  function add() {
    const name = draft.trim();
    if (!name) return;
    const why = toolProblem(name);
    setProblem(why);
    if (why) return;
    if (!tools.includes(name)) onChange([...tools, name].sort());
    setDraft("");
    setAdding(false);
  }

  return (
    <fieldset className="tk-tools-field">
      <legend className="tk-field-label">Permitted tools</legend>
      <div className="tk-chips">
        {tools.map((tool) => (
          <span key={tool} className="tk-chip">
            {tool}
            <button type="button" className="tk-chip-remove" aria-label={`Remove ${tool}`} onClick={() => onChange(tools.filter((t) => t !== tool))}>
              <XIcon />
            </button>
          </span>
        ))}
        {!adding && (
          <Button variant="ghost" size={phone ? "lg" : "sm"} icon={<PlusIcon />} onClick={() => setAdding(true)}>
            Add tool
          </Button>
        )}
      </div>
      {adding && (
        <div className="tk-chip-add">
          <div className="tk-chip-add-field">
          <TextField
            label="Tool name"
            hideLabel
            value={draft}
            // Focus moves to the field that just appeared: the button that opened it is gone.
            // eslint-disable-next-line jsx-a11y/no-autofocus
            autoFocus
            placeholder="Bash"
            error={problem ?? undefined}
            onChange={setDraft}
            onKeyDown={(event) => {
              // Ctrl/⌘+Enter is the window's "create": it goes on to the modal.
              if (event.key === "Enter" && !event.ctrlKey && !event.metaKey) {
                // Enter adds the tool; it must not also create the task.
                event.preventDefault();
                event.stopPropagation();
                add();
              }
            }}
          />
          </div>
          <Button variant="secondary" size={phone ? "lg" : "md"} onClick={add}>
            Add
          </Button>
          <Button
            variant="ghost"
            size={phone ? "lg" : "md"}
            onClick={() => {
              setAdding(false);
              setDraft("");
              setProblem(null);
            }}
          >
            Cancel
          </Button>
        </div>
      )}
      <p className="tk-field-hint">Allowed without asking while the session holds the task.</p>
    </fieldset>
  );
}
