import { useState, type ReactNode } from "react";
import type { TaskStatus } from "../../api/client";
import { useProjects } from "../../queries";
import { dependencyChoices, statusLabel, taskRef, useTasks } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { Button, ResponsiveOverlay, SearchField, taskTone, type OverlayTriggerProps } from "../ui";

/** A task the picker must be able to show even when the board does not list it (the list is capped). */
export type KnownTask = { task_id: string; title: string; status: TaskStatus };

/**
 * "This task waits for": choose the tasks that must be done first, several at once, as a popover on a
 * desktop and a sheet on a phone. Nothing changes until the primary button: `onSave` gets the whole
 * list and `close` for when it has gone through.
 */
export function DependencyPicker({
  taskId,
  projectId,
  chosen,
  known,
  after,
  saveLabel,
  saving = false,
  error = null,
  onSave,
  onOpen,
  trigger,
}: {
  /** The task that waits (undefined while it is being written): never a choice itself. */
  taskId: string | undefined;
  projectId: string | null;
  chosen: readonly string[];
  known: readonly KnownTask[];
  /** Tasks that already come after this one: choosing one would make both wait for ever. */
  after: ReadonlySet<string>;
  saveLabel: string;
  saving?: boolean;
  error?: Error | null;
  onSave: (taskIds: string[], close: () => void) => void;
  onOpen?: () => void;
  trigger: (props: OverlayTriggerProps) => ReactNode;
}) {
  const phone = useIsMobile();
  const [picked, setPicked] = useState<readonly string[]>(chosen);
  const size = phone ? "lg" : "md";

  return (
    <ResponsiveOverlay
      title="This task waits for"
      hint="Esc closes"
      width={400}
      trigger={trigger}
      onOpenChange={(open) => {
        // Every opening starts from what is stored, not from a choice that was given up.
        if (open) {
          setPicked(chosen);
          onOpen?.();
        }
      }}
      footer={({ close }) => (
        <div className="tk-pick-footer">
          {!phone && (
            <Button variant="ghost" size={size} onClick={close}>
              Cancel
            </Button>
          )}
          <Button variant="primary" size={size} block={phone} loading={saving} onClick={() => onSave([...picked], close)}>
            {saveLabel}
          </Button>
        </div>
      )}
    >
      {() => (
        <Choices
          taskId={taskId}
          projectId={projectId}
          chosen={chosen}
          picked={picked}
          known={known}
          after={after}
          onChange={setPicked}
          error={error}
        />
      )}
    </ResponsiveOverlay>
  );
}

// The server's limit (board/dependencies.py MAX_DEPENDENCIES).
const MAX_DEPENDENCIES = 20;

function Choices({
  taskId,
  projectId,
  chosen,
  picked,
  known,
  after,
  onChange,
  error,
}: {
  taskId: string | undefined;
  projectId: string | null;
  chosen: readonly string[];
  picked: readonly string[];
  known: readonly KnownTask[];
  after: ReadonlySet<string>;
  onChange: (picked: readonly string[]) => void;
  error: Error | null;
}) {
  const phone = useIsMobile();
  const [query, setQuery] = useState("");
  const board = useTasks();
  const projects = useProjects().data;
  // The stored ones lead the list and stay where they are while they are ticked and unticked.
  const choices = dependencyChoices(board.data ?? [], { taskId, projectId, chosen, known, after });
  const wanted = query.trim().toLowerCase();
  const visible = choices.filter((c) => `${taskRef(c.task_id)} ${c.task_id} ${c.title}`.toLowerCase().includes(wanted));
  const full = picked.length >= MAX_DEPENDENCIES;

  return (
    <div className="tk-pick-tasks">
      <SearchField block value={query} onChange={setQuery} label="Search tasks" data-autofocus={phone ? undefined : true} />
      {/* On a phone the list takes the focus: in the search field the keyboard would cover it. */}
      <div className="tk-pick-list" role="group" aria-label="Tasks to wait for" tabIndex={-1} data-autofocus={phone || undefined}>
        {visible.map((choice) => {
          const checked = picked.includes(choice.task_id);
          const slug = choice.project_id === projectId ? undefined : projects?.find((p) => p.project_id === choice.project_id)?.slug;
          return (
            // Its text (title, status, ID) is one span deeper than the rule looks.
            // eslint-disable-next-line jsx-a11y/label-has-associated-control
            <label key={choice.task_id} className="tk-pick-task ui-hue" data-tone={taskTone(choice.status)}>
              <input
                type="checkbox"
                className="tk-check"
                checked={checked}
                disabled={!checked && full}
                onChange={() => onChange(checked ? picked.filter((id) => id !== choice.task_id) : [...picked, choice.task_id])}
              />
              <span className="tk-pick-task-text">
                <span className="tk-pick-task-title">{choice.title}</span>
                <span className="tk-rel-meta">
                  <span className="tk-rel-status">{statusLabel(choice.status)}</span>
                  <span className="tk-mono">{taskRef(choice.task_id)}</span>
                  {slug && <span>{slug}</span>}
                </span>
              </span>
            </label>
          );
        })}
        {visible.length === 0 && (
          <p className="tk-field-hint" role="status">
            {board.isPending ? "Reading the board…" : wanted ? `Nothing matches “${query.trim()}”.` : "There is no other open task to wait for."}
          </p>
        )}
      </div>
      <p className="tk-field-hint">
        {full
          ? `A task can wait for ${MAX_DEPENDENCIES} others at most.`
          : after.size > 0
            ? "Tasks that already come after this one are left out: they would wait for each other."
            : "No session can take the task until all of these are done."}
      </p>
      {board.error && !board.data && (
        <p role="alert" className="tk-error">
          Could not read the board: {board.error.message}
        </p>
      )}
      {error && (
        <p role="alert" className="tk-error">
          {error.message}
        </p>
      )}
    </div>
  );
}
